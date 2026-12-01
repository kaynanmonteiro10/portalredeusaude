"""Relatório de clínicas com guias/orçamentos sem solicitação de pagamento.

Somente leitura no S4E. Coleta, por clínica credenciada, os orçamentos e
procedimentos (guias) do período e identifica quais ainda não tiveram
"baixa" (solicitação/pagamento). Persiste em SQLite e oferece exportação.
"""
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

import s4e_connector as s4e
import xlsx_simple as xlsx

ORCAMENTO_PATH = "/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx"
MAX_CLINICAS = 2000
WORKERS = 12
PER_PAGE = 50
MAX_PAGE = 200

_lock = threading.Lock()
_job = {
    "running": False, "runId": None, "phase": "inicio", "message": "",
    "percent": 0, "done": 0, "total": 0, "error": "",
    "startedAt": None, "finishedAt": None,
}
_connection = None
_credentials = None
_busy = None


def configure(connection, credentials, busy):
    global _connection, _credentials, _busy
    _connection, _credentials, _busy = connection, credentials, busy


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _update(**values):
    with _lock:
        _job.update(values)


def job_status():
    with _lock:
        return dict(_job)


def ensure_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS guias_runs (
            id TEXT PRIMARY KEY,
            inicio TEXT NOT NULL DEFAULT '',
            fim TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running',
            clinicas INTEGER NOT NULL DEFAULT 0,
            com_pendencia INTEGER NOT NULL DEFAULT 0,
            total_orcamentos INTEGER NOT NULL DEFAULT 0,
            total_guias INTEGER NOT NULL DEFAULT 0,
            guias_sem_pagamento INTEGER NOT NULL DEFAULT 0,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            created_by TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT ''
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS guias_clinicas (
            run_id TEXT NOT NULL,
            codigo TEXT NOT NULL,
            nome TEXT NOT NULL DEFAULT '',
            cnpj TEXT NOT NULL DEFAULT '',
            situacao TEXT NOT NULL DEFAULT '',
            qtd_orcamentos INTEGER NOT NULL DEFAULT 0,
            qtd_guias INTEGER NOT NULL DEFAULT 0,
            guias_sem_pagamento INTEGER NOT NULL DEFAULT 0,
            valor_total REAL NOT NULL DEFAULT 0,
            valor_sem_pagamento REAL NOT NULL DEFAULT 0,
            realizacao_mais_antiga TEXT NOT NULL DEFAULT '',
            dias_pendencia INTEGER NOT NULL DEFAULT 0,
            emails TEXT NOT NULL DEFAULT '',
            telefones TEXT NOT NULL DEFAULT '',
            detalhes TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (run_id, codigo)
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS guias_clinicas_run ON guias_clinicas(run_id)")


def _norm(text):
    text = re.sub(r"[^A-Z0-9]+", " ", str(text or "").upper())
    return re.sub(r"\s+", " ", text).strip()


def _money(text):
    n = re.sub(r"[^\d,]", "", str(text or ""))
    if not n:
        return 0.0
    return float(n.replace(",", "."))


def _parse_date(text):
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", str(text or "").strip())
    if not m:
        return ""
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"


def start_run(start, end, usuario=""):
    if _busy():
        raise s4e.ConnectorError("Aguarde outra consulta ou apuração terminar antes de consultar as guias.")
    run_id = str(uuid.uuid4())
    with _lock:
        if _job["running"]:
            raise s4e.ConnectorError("Já existe uma consulta de guias em andamento. Aguarde a conclusão.")
        _job.update(
            running=True, runId=run_id, phase="inicio",
            message="Preparando a consulta de guias sem pagamento...", percent=1,
            done=0, total=0, error="", startedAt=_stamp(), finishedAt=None,
        )
    inserted = False
    try:
        with _connection() as db:
            db.execute(
                "INSERT INTO guias_runs(id, inicio, fim, status, started_at, created_by) "
                "VALUES (?, ?, ?, 'running', ?, ?)",
                (run_id, start.isoformat(), end.isoformat(), _stamp(), usuario),
            )
            db.commit()
            inserted = True
        threading.Thread(target=_worker, args=(run_id, start, end), name="s4e-guias", daemon=True).start()
    except Exception as exc:
        if inserted:
            try:
                with _connection() as db:
                    db.execute(
                        "UPDATE guias_runs SET status='error', finished_at=?, error=? WHERE id=?",
                        (_stamp(), str(exc), run_id),
                    )
                    db.commit()
            except Exception:
                pass
        _update(running=False, phase="erro", error=str(exc), finishedAt=_stamp())
        raise
    return run_id


def _listar_clinicas(session):
    raw, headers = session.get(ORCAMENTO_PATH, timeout=90)
    page = s4e._decode(raw, headers)
    if s4e._looks_logged_out(page):
        raise s4e.ConnectorError("A sessão do S4E expirou durante a listagem de clínicas.")
    match = re.search(r'<select[^>]*name="CMB_Filial"[^>]*>(.*?)</select>', page, re.I | re.S)
    if not match:
        raise s4e.ConnectorError("O relatório de orçamento não listou as clínicas.")
    opts = re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', match.group(1), re.I | re.S)
    return [(v, re.sub(r"<[^>]+>", "", t).strip()) for v, t in opts if v and v != "-1"][:MAX_CLINICAS]


def _fetch_clinica(session, code, start_br, end_br):
    """Retorna (orcamentos_set, lista_detalhes) para uma clínica."""
    sess = session.clone()
    raw, headers = sess.get(ORCAMENTO_PATH, timeout=90)
    page = s4e._decode(raw, headers)
    if s4e._looks_logged_out(page):
        raise s4e.ConnectorError("Sessão expirada.")
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = start_br
    payload["TXT_DataFinal"] = end_br
    payload["CMB_Filial"] = code
    payload["BTN_Buscar"] = "Buscar"
    raw, headers = sess.post(ORCAMENTO_PATH, payload, timeout=120)
    page = s4e._decode(raw, headers)
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.I | re.S)
    orcamentos = set()
    detalhes = []
    for tr in rows[2:]:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.I | re.S)
        vals = [re.sub(r"<[^>]+>", "", c).strip() for c in cells]
        if len(vals) < 6:
            continue
        orc, data_orc, cliente, procedimento, dentista, data_baixa = vals[0], vals[1], vals[2], vals[3], vals[4], vals[5]
        if not orc.isdigit():
            continue
        orcamentos.add(orc)
        detalhes.append({
            "orcamento": orc,
            "data": _parse_date(data_orc),
            "cliente": cliente,
            "procedimento": procedimento,
            "prestador": dentista,
            "baixa": _parse_date(data_baixa),
        })
    return orcamentos, detalhes


def _mapa_cnpj(session, start, end):
    """Mapeia nome normalizado -> CNPJ a partir do relatório de faturamento."""
    try:
        rows = s4e.fetch_faturamento_rows(session, start.strftime("%d/%m/%Y"), end.strftime("%d/%m/%Y"))
    except Exception:
        return {}
    mapa = {}
    for row in rows:
        nome = _norm(row.get("empresa") or row.get("cliente"))
        doc = re.sub(r"\D", "", str(row.get("documento") or ""))
        if nome and doc and len(doc) >= 11:
            mapa.setdefault(nome, doc)
    return mapa


def _worker(run_id, start, end):
    started = time.monotonic()
    start_br = start.strftime("%d/%m/%Y")
    end_br = end.strftime("%d/%m/%Y")
    try:
        _update(phase="s4e", percent=3, message="Abrindo a sessão do S4E...")
        session = s4e.ensure_session()

        _update(phase="clinicas", percent=5, message="Listando clínicas credenciadas...")
        clinicas = _listar_clinicas(session)
        if not clinicas:
            raise s4e.ConnectorError("Nenhuma clínica encontrada no S4E.")

        _update(phase="cnpj", percent=8, message="Mapeando CNPJs a partir do faturamento...")
        cnpj_por_nome = _mapa_cnpj(session, start, end)

        total = len(clinicas)
        _update(phase="coleta", percent=10, total=total, done=0,
                message=f"Consultando {total} clínicas no S4E...")

        resultados = []
        done = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {pool.submit(_fetch_clinica, session, code, start_br, end_br): (code, nome)
                       for code, nome in clinicas}
            for future in as_completed(futures, timeout=1800):
                code, nome = futures[future]
                done += 1
                try:
                    orcamentos, detalhes = future.result()
                except Exception:
                    orcamentos, detalhes = set(), []
                if not orcamentos:
                    if done % 25 == 0 or done == total:
                        _update(done=done, percent=10 + round(85 * done / max(total, 1)),
                                message=f"Consultando clínicas ({done}/{total})...")
                    continue
                sem_pagamento = [d for d in detalhes if not d["baixa"]]
                datas_sem = sorted(d["data"] for d in sem_pagamento if d["data"])
                mais_antiga = datas_sem[0] if datas_sem else ""
                dias = 0
                if mais_antiga:
                    try:
                        dias = (date.today() - date.fromisoformat(mais_antiga)).days
                    except ValueError:
                        dias = 0
                contatos = {}
                try:
                    contatos = s4e.fetch_contacts(session.clone(), code, "")
                except Exception:
                    contatos = {}
                resultados.append({
                    "run_id": run_id, "codigo": code, "nome": nome,
                    "cnpj": cnpj_por_nome.get(_norm(nome), ""),
                    "situacao": "Credenciada",
                    "qtd_orcamentos": len(orcamentos),
                    "qtd_guias": len(detalhes),
                    "guias_sem_pagamento": len(sem_pagamento),
                    "valor_total": 0.0,
                    "valor_sem_pagamento": 0.0,
                    "realizacao_mais_antiga": mais_antiga,
                    "dias_pendencia": dias,
                    "emails": ",".join(contatos.get("emails") or []),
                    "telefones": ",".join(contatos.get("phones") or []),
                    "detalhes": json.dumps(detalhes, ensure_ascii=False),
                })
                if done % 25 == 0 or done == total:
                    _update(done=done, percent=10 + round(85 * done / max(total, 1)),
                            message=f"Consultando clínicas ({done}/{total})...")

        _update(phase="salvar", percent=95, message="Salvando os resultados...")
        com_pendencia = sum(1 for r in resultados if r["guias_sem_pagamento"] > 0)
        total_orc = sum(r["qtd_orcamentos"] for r in resultados)
        total_guias = sum(r["qtd_guias"] for r in resultados)
        guias_sem = sum(r["guias_sem_pagamento"] for r in resultados)
        with _connection() as db:
            db.executemany(
                "INSERT INTO guias_clinicas(run_id, codigo, nome, cnpj, situacao, qtd_orcamentos, "
                "qtd_guias, guias_sem_pagamento, valor_total, valor_sem_pagamento, "
                "realizacao_mais_antiga, dias_pendencia, emails, telefones, detalhes) "
                "VALUES (:run_id, :codigo, :nome, :cnpj, :situacao, :qtd_orcamentos, "
                ":qtd_guias, :guias_sem_pagamento, :valor_total, :valor_sem_pagamento, "
                ":realizacao_mais_antiga, :dias_pendencia, :emails, :telefones, :detalhes)",
                resultados,
            )
            db.execute(
                "UPDATE guias_runs SET status='done', finished_at=?, clinicas=?, com_pendencia=?, "
                "total_orcamentos=?, total_guias=?, guias_sem_pagamento=?, error='' WHERE id=?",
                (_stamp(), len(resultados), com_pendencia, total_orc, total_guias, guias_sem, run_id),
            )
            db.commit()
        _update(
            running=False, phase="fim", percent=100, finishedAt=_stamp(),
            message=(
                f"Consulta concluída: {com_pendencia} clínica(s) com guias sem pagamento "
                f"de um total de {len(resultados)} com orçamentos."
            ),
        )
    except Exception as exc:
        message = str(exc) or "Falha inesperada na consulta de guias."
        try:
            with _connection() as db:
                db.execute(
                    "UPDATE guias_runs SET status='error', finished_at=?, error=? WHERE id=?",
                    (_stamp(), message, run_id),
                )
                db.commit()
        finally:
            _update(running=False, phase="erro", error=message, message=message, finishedAt=_stamp())


def latest_run(db):
    row = db.execute(
        "SELECT * FROM guias_runs ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"], "inicio": row["inicio"], "fim": row["fim"],
        "status": row["status"], "clinicas": row["clinicas"],
        "comPendencia": row["com_pendencia"],
        "totalOrcamentos": row["total_orcamentos"],
        "totalGuias": row["total_guias"],
        "guiasSemPagamento": row["guias_sem_pagamento"],
        "startedAt": row["started_at"], "finishedAt": row["finished_at"],
        "createdBy": row["created_by"], "error": row["error"],
    }


def list_clinicas(db, run_id, search="", apenas_pendentes=False, page=1, per_page=PER_PAGE):
    page = max(1, min(int(page or 1), 10000))
    per_page = max(1, min(int(per_page or PER_PAGE), MAX_PAGE))
    offset = (page - 1) * per_page
    clauses = ["run_id = ?"]
    params = [run_id]
    if apenas_pendentes:
        clauses.append("guias_sem_pagamento > 0")
    if search:
        clauses.append("(nome LIKE ? OR cnpj LIKE ? OR codigo LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    where = " AND ".join(clauses)
    total = db.execute(f"SELECT COUNT(*) AS n FROM guias_clinicas WHERE {where}", params).fetchone()["n"]
    rows = db.execute(
        f"SELECT * FROM guias_clinicas WHERE {where} "
        "ORDER BY guias_sem_pagamento DESC, dias_pendencia DESC, nome ASC "
        "LIMIT ? OFFSET ?",
        params + [per_page, offset],
    ).fetchall()
    items = []
    for row in rows:
        items.append({
            "codigo": row["codigo"], "nome": row["nome"], "cnpj": row["cnpj"],
            "situacao": row["situacao"],
            "qtdOrcamentos": row["qtd_orcamentos"],
            "qtdGuias": row["qtd_guias"],
            "guiasSemPagamento": row["guias_sem_pagamento"],
            "realizacaoMaisAntiga": row["realizacao_mais_antiga"],
            "diasPendencia": row["dias_pendencia"],
            "emails": row["emails"].split(",") if row["emails"] else [],
            "telefones": row["telefones"].split(",") if row["telefones"] else [],
        })
    return {"items": items, "total": total, "page": page, "perPage": per_page}


def detalhe_clinica(db, run_id, codigo):
    row = db.execute(
        "SELECT * FROM guias_clinicas WHERE run_id = ? AND codigo = ?", (run_id, codigo)
    ).fetchone()
    if not row:
        return None
    try:
        detalhes = json.loads(row["detalhes"] or "[]")
    except (TypeError, ValueError):
        detalhes = []
    return {
        "codigo": row["codigo"], "nome": row["nome"], "cnpj": row["cnpj"],
        "situacao": row["situacao"],
        "qtdOrcamentos": row["qtd_orcamentos"],
        "qtdGuias": row["qtd_guias"],
        "guiasSemPagamento": row["guias_sem_pagamento"],
        "realizacaoMaisAntiga": row["realizacao_mais_antiga"],
        "diasPendencia": row["dias_pendencia"],
        "emails": row["emails"].split(",") if row["emails"] else [],
        "telefones": row["telefones"].split(",") if row["telefones"] else [],
        "detalhes": detalhes,
    }


def export_xlsx(db, run_id):
    run = db.execute("SELECT * FROM guias_runs WHERE id = ?", (run_id,)).fetchone()
    if not run:
        raise ValueError("Consulta não encontrada.")
    rows = db.execute(
        "SELECT * FROM guias_clinicas WHERE run_id = ? "
        "ORDER BY guias_sem_pagamento DESC, dias_pendencia DESC, nome ASC",
        (run_id,),
    ).fetchall()
    header = [
        "Código", "Clínica", "CNPJ", "Situação",
        "Orçamentos", "Total de guias", "Guias sem pagamento",
        "Realização mais antiga", "Dias de pendência",
        "E-mails", "Telefones",
    ]
    body = [header]
    for row in rows:
        body.append([
            row["codigo"], row["nome"], row["cnpj"], row["situacao"],
            row["qtd_orcamentos"], row["qtd_guias"], row["guias_sem_pagamento"],
            row["realizacao_mais_antiga"], row["dias_pendencia"],
            row["emails"], row["telefones"],
        ])
    detalhes_header = [
        "Código", "Clínica", "Orçamento", "Data", "Cliente",
        "Procedimento", "Prestador", "Data baixa",
    ]
    detalhes_body = [detalhes_header]
    for row in rows:
        try:
            itens = json.loads(row["detalhes"] or "[]")
        except (TypeError, ValueError):
            itens = []
        for item in itens:
            detalhes_body.append([
                row["codigo"], row["nome"], item.get("orcamento", ""),
                item.get("data", ""), item.get("cliente", ""),
                item.get("procedimento", ""), item.get("prestador", ""),
                item.get("baixa", ""),
            ])
    resumo = [
        ["Relatório de guias sem solicitação de pagamento — S4E"],
        ["Período", f"{run['inicio']} a {run['fim']}"],
        ["Executada em", run["finished_at"] or run["started_at"]],
        ["Responsável", run["created_by"]],
        ["Clínicas com orçamentos", run["clinicas"]],
        ["Clínicas com pendência", run["com_pendencia"]],
        ["Total de orçamentos", run["total_orcamentos"]],
        ["Total de guias", run["total_guias"]],
        ["Guias sem pagamento", run["guias_sem_pagamento"]],
        [],
        ["Como ler", "Guias sem pagamento = procedimentos sem data de baixa no S4E."],
        ["Somente leitura", "A consulta não altera, cancela nem baixa guia no S4E."],
    ]
    sheets = [
        ("Resumo", resumo),
        ("Clínicas", body),
        ("Detalhes", detalhes_body),
    ]
    body_bytes = xlsx.build(sheets)
    filename = f"guias_sem_pagamento_{run['inicio']}_a_{run['fim']}.xlsx"
    return body_bytes, filename
