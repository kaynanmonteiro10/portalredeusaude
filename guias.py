"""Guias baixadas sem solicitação de pagamento (produtividade em aberto) — S4E, somente leitura.

Fonte: Produtividade > Financeiro > Andamento > Sintético
(/SYS/Clinico/Pesquisa/ConsultaProdutividadeAbertoDentistas.aspx) — lista as clínicas
com procedimentos realizados que ainda não entraram em nenhum lote de pagamento.

Para cada clínica o S4E abre o detalhe por dentista
(/SYS/Clinico/Pesquisa/ConsultaProdutividadeAberto.aspx) com data, beneficiário,
procedimento e guia (GTO). A situação do estabelecimento vem do cadastro da filial
(/SYS/Cadastro/CadastroFILIALModal.aspx).
"""

import html
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone

import s4e_connector as s4e
import s4e_vendas
from s4e_retornos import ReturnTableParser

REPORT_PATH = "/SYS/Clinico/Pesquisa/ConsultaProdutividadeAbertoDentistas.aspx"
DETAIL_PATH = "/SYS/Clinico/Pesquisa/ConsultaProdutividadeAberto.aspx"
CLINIC_PATH = "/SYS/Cadastro/CadastroFILIALModal.aspx"
HEADER_TTL = 30 * 60
MAX_DENTISTS = 500
WORKERS = 6

_lock = threading.Lock()
_job = {"running": False, "start": "", "end": "", "force": False, "message": "", "done": 0,
        "total": 0, "error": "", "startedAt": None, "finishedAt": None}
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


def period(payload):
    if not isinstance(payload, dict):
        raise ValueError("Informe o período em um objeto JSON.")
    end = date.fromisoformat(payload.get("end") or date.today().isoformat())
    start = date.fromisoformat(payload.get("start") or end.replace(day=1).isoformat())
    if start > end or (end - start).days > 92 or end > date.today():
        raise ValueError("Escolha até 93 dias, sem datas futuras.")
    return start, end


def ensure_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS guias_abertos (
            inicio TEXT NOT NULL,
            fim TEXT NOT NULL,
            payload TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            PRIMARY KEY (inicio, fim)
        )"""
    )


# ── HTTP ────────────────────────────────────────────────────────────────────
def _checked(raw, headers):
    page = s4e._decode(raw, headers)
    if s4e._looks_logged_out(page) or "TXT_CPF" in s4e._parse_inputs(page):
        raise s4e.ConnectorError("A sessão do S4E expirou durante a consulta das guias em aberto.")
    return page


def _text(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _input_value(page, name):
    match = re.search(r'<input\b[^>]*\bname="' + re.escape(name) + r'"[^>]*>', page, re.I)
    if not match:
        return ""
    value = re.search(r'\bvalue="([^"]*)"', match.group(0), re.I)
    return html.unescape(value.group(1)).strip() if value else ""


def _selected_text(page, name):
    match = re.search(
        r'<select\b[^>]*\bname="' + re.escape(name) + r'"[^>]*>(.*?)</select>', page, re.I | re.S
    )
    if not match:
        return ""
    chosen = re.search(r'<option\b[^>]*\bselected\b[^>]*>(.*?)</option>', match.group(1), re.I | re.S)
    if not chosen:
        return ""
    return _text(chosen.group(1))


# ── Leitura da grade sintética (clínica > dentista) ─────────────────────────
def parse_report(page):
    clinics = []
    current = None
    for row in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", page, re.I | re.S):
        chunk = row.group(1)
        link = re.search(r"CodigoClinica=(\d+)&(?:amp;)?CodigoDentista=(\d+)", chunk, re.I)
        if link and current is not None:
            cells = re.findall(r"<td\b[^>]*>(.*?)</td>", chunk, re.I | re.S)
            if len(cells) >= 3:
                count = _text(cells[1])
                if not current.get("codigo"):
                    current["codigo"] = link.group(1)
                current["dentistas"].append({
                    "codigoClinica": link.group(1),
                    "codigoDentista": link.group(2),
                    "nome": _text(cells[0]),
                    "procedimentos": int(count) if count.isdigit() else 0,
                    "valor": s4e._money(_text(cells[2])),
                })
            continue
        header = re.search(r'<td[^>]*\bcolspan="?4"?[^>]*>(.*?)</td>', chunk, re.I | re.S)
        if header:
            name = _text(header.group(1))
            if name:
                current = {"codigo": "", "nome": name, "dentistas": []}
                clinics.append(current)
    return [clinic for clinic in clinics if clinic["dentistas"]]


DETAIL_PROC_RE = re.compile(r"(\d+\s*-\s*[^<>]+?\[GTO\s*[A-Z0-9]+\])", re.I)


def parse_detail(page):
    """Linhas do detalhe por dentista: data, beneficiário, procedimento (com GTO) e valor.

    A grade tem tabelas aninhadas (ícones de banco de arquivos e ficha clínica) dentro de uma
    célula, então usamos o parser de tabela por profundidade em vez de regex de <td>.
    """
    parser = ReturnTableParser("GRD_Resultado")
    parser.feed(page)
    rows = []
    for cells in parser.rows:
        texts = [re.sub(r"\s+", " ", cell["text"]).strip() for cell in cells]
        date_value = next((text for text in texts if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text)), "")
        if not date_value:
            continue
        index = texts.index(date_value)
        beneficiary = texts[index + 1] if index + 1 < len(texts) else ""
        procedure, gto = "", ""
        for text in texts[index + 2:]:
            match = DETAIL_PROC_RE.search(text)
            if not match:
                continue
            procedure = match.group(1).strip()
            found = re.search(r"\[GTO\s*([A-Z0-9]+)\]", procedure, re.I)
            if found:
                gto = found.group(1)
                procedure = re.sub(r"\s*\[GTO\s*[A-Z0-9]+\]\s*$", "", procedure, flags=re.I).strip()
            break
        value = 0.0
        for text in reversed(texts):
            money = re.search(r"R\$\s*[\d.]+,\d{2}", text)
            if money:
                value = s4e._money(money.group(0))
                break
        rows.append({
            "data": date_value,
            "beneficiario": beneficiary,
            "procedimento": procedure,
            "gto": gto,
            "valor": value,
        })
    return rows


def parse_clinic(page):
    return {
        "nome": _input_value(page, "TXT_nmfilial") or _input_value(page, "TXT_RazaoSocial"),
        "razao": _input_value(page, "TXT_RazaoSocial"),
        "documento": _input_value(page, "TXT_nrcgc"),
        "situacao": _selected_text(page, "CMB_flativa"),
        "rede": _selected_text(page, "CMB_TipoRede"),
        "endereco": _input_value(page, "TXT_EndLogradouro"),
        "cep": _input_value(page, "TXT_LogCep"),
        "responsavel": _input_value(page, "TXT_NomeResponsavelClinica"),
    }


# ── Consultas ───────────────────────────────────────────────────────────────
def _search(session, start, end):
    raw, headers = session.get(REPORT_PATH, timeout=60)
    page = _checked(raw, headers)
    fields = s4e._parse_inputs(page)
    fields.update(
        TXT_DataInicial=start.strftime("%d/%m/%Y"),
        TXT_DataFinal=end.strftime("%d/%m/%Y"),
        TXT_NomeClinica="",
        BTN_Buscar="Buscar",
    )
    fields.pop("lst_centro_custo", None)
    raw, headers = session.post(REPORT_PATH, fields, timeout=240)
    return _checked(raw, headers)


def _clinic_status(session, codigo):
    raw, headers = session.get(f"{CLINIC_PATH}?operacao=4&cdfilial={codigo}", timeout=90)
    return parse_clinic(_checked(raw, headers))


def _detail(session, codigo_clinica, codigo_dentista, start, end):
    path = (
        f"{DETAIL_PATH}?CodigoClinica={codigo_clinica}&CodigoDentista={codigo_dentista}"
        f"&DataInicial={start.strftime('%d/%m/%Y')}&DataFinal={end.strftime('%d/%m/%Y')}&Modal=1"
    )
    raw, headers = session.get(path, timeout=120)
    return parse_detail(_checked(raw, headers))


def _run(pool, session, tasks, progress, label, done_count):
    """Executa tarefas HTTP em paralelo devolvendo {chave: resultado} tolerante a falhas."""
    results = {}
    done = done_count
    total = done_count + len(tasks)
    futures = {
        pool.submit(function, session.clone(), *args): key for key, function, args in tasks
    }
    for future in as_completed(futures):
        key = futures[future]
        try:
            results[key] = future.result()
        except Exception:  # noqa: BLE001 - uma clínica/dentista ilegível não derruba a consulta
            results[key] = None
        done += 1
        progress(f"{label} ({done}/{total})...", done, total)
    return results


def fetch_open(session, start, end, progress):
    progress("Consultando as guias em aberto no S4E...", 0, 1)
    clinics = parse_report(_search(session, start, end))
    if not clinics:
        progress("Nenhuma guia em aberto no período.", 1, 1)
        return []

    codes = sorted({clinic["codigo"] for clinic in clinics if clinic["codigo"]})
    dentists = [dentist for clinic in clinics for dentist in clinic["dentistas"]]
    if len(dentists) > MAX_DENTISTS:
        raise s4e.ConnectorError(
            f"O período tem {len(dentists)} dentistas com guias em aberto, acima do limite de "
            f"{MAX_DENTISTS}. Reduza o período e consulte em partes."
        )

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        status = _run(
            pool, session,
            [(code, _clinic_status, (code,)) for code in codes],
            progress, "Lendo a situação das clínicas", 0,
        )
        details = _run(
            pool, session,
            [((dentist["codigoClinica"], dentist["codigoDentista"]), _detail,
              (dentist["codigoClinica"], dentist["codigoDentista"], start, end)) for dentist in dentists],
            progress, "Lendo os procedimentos", len(codes),
        )

    for clinic in clinics:
        info = status.get(clinic["codigo"]) or {}
        clinic.update(
            razao=info.get("razao", ""),
            documento=info.get("documento", ""),
            situacao=info.get("situacao", ""),
            rede=info.get("rede", ""),
            endereco=info.get("endereco", ""),
            cep=info.get("cep", ""),
            responsavel=info.get("responsavel", ""),
        )
        clinic["credenciada"] = bool(
            (clinic["situacao"] or "").upper().startswith("ATIVO")
            and (clinic["rede"] or "").lower().startswith("credenc")
        )
        procedures = []
        for dentist in clinic["dentistas"]:
            rows = details.get((dentist["codigoClinica"], dentist["codigoDentista"])) or []
            dentist["linhas"] = rows
            for row in rows:
                procedures.append({**row, "dentista": dentist["nome"]})
        clinic["procedimentos"] = procedures
        clinic["totalProcedimentos"] = sum(dentist["procedimentos"] for dentist in clinic["dentistas"])
        clinic["totalValor"] = round(sum(dentist["valor"] for dentist in clinic["dentistas"]), 2)
        clinic["dentistas"] = [
            {k: v for k, v in dentist.items() if k != "linhas"} for dentist in clinic["dentistas"]
        ]
    clinics.sort(key=lambda clinic: (-clinic["totalValor"], clinic["nome"]))
    progress(
        f"Consulta concluída: {len(clinics)} clínica(s) com guias em aberto.",
        1, 1,
    )
    return clinics


# ── Cache e consulta ────────────────────────────────────────────────────────
def _stamp_age(checked_at):
    if not checked_at:
        return None
    try:
        stamp = datetime.fromisoformat(checked_at)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - stamp).total_seconds()
    except ValueError:
        return None


def _load(db, start, end):
    row = db.execute(
        "SELECT payload, checked_at FROM guias_abertos WHERE inicio = ? AND fim = ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    if not row:
        return [], ""
    try:
        return json.loads(row["payload"]).get("clinicas", []), row["checked_at"]
    except (TypeError, ValueError):
        return [], ""


def _store(db, start, end, clinics):
    db.execute(
        "INSERT INTO guias_abertos(inicio, fim, payload, checked_at) VALUES(?, ?, ?, ?) "
        "ON CONFLICT(inicio, fim) DO UPDATE SET payload = excluded.payload, checked_at = excluded.checked_at",
        (start.isoformat(), end.isoformat(),
         json.dumps({"clinicas": clinics}, ensure_ascii=False), _stamp()),
    )


def overview(db, start, end):
    clinics, checked_at = _load(db, start, end)
    age = _stamp_age(checked_at)
    return {
        "inicio": start.isoformat(),
        "fim": end.isoformat(),
        "clinicas": clinics,
        "consultadoEm": checked_at,
        "desatualizado": age is None or age > HEADER_TTL,
        "totais": {
            "clinicas": len(clinics),
            "dentistas": sum(len(clinic.get("dentistas") or []) for clinic in clinics),
            "procedimentos": sum(clinic.get("totalProcedimentos") or 0 for clinic in clinics),
            "valor": round(sum(clinic.get("totalValor") or 0 for clinic in clinics), 2),
        },
        "job": job_status(),
    }


def start_sync(start, end, force=False):
    if _busy():
        raise s4e.ConnectorError("Aguarde outra consulta ou apuração terminar antes de atualizar as guias.")
    with _lock:
        if _job["running"]:
            raise s4e.ConnectorError("A consulta das guias já está em andamento. Aguarde a conclusão.")
        _job.update(running=True, start=start.isoformat(), end=end.isoformat(), force=bool(force),
                    message="Abrindo uma sessão de consulta no S4E...", done=0, total=1,
                    error="", startedAt=_stamp(), finishedAt=None)
    try:
        threading.Thread(target=_worker, args=(start, end, bool(force)), name="s4e-guias", daemon=True).start()
    except Exception:
        _update(running=False, finishedAt=_stamp())
        raise


def _worker(start, end, force):
    try:
        session = s4e_vendas.open_session(_credentials())

        def progress(message, done, total):
            _update(message=message, done=done, total=total)

        clinics = fetch_open(session, start, end, progress)
        with _connection() as db:
            _store(db, start, end, clinics)
        total = sum(clinic["totalValor"] for clinic in clinics)
        _update(message=(f"Consulta concluída: {len(clinics)} clínica(s) com guias baixadas sem "
                         f"solicitação de pagamento (R$ {total:,.2f}) de "
                         f"{start:%d/%m/%Y} a {end:%d/%m/%Y}.".replace(",", ".")), error="")
    except Exception as exc:  # noqa: BLE001
        _update(error=str(exc), message="A consulta não foi concluída. Os dados anteriores foram preservados.")
    finally:
        _update(running=False, finishedAt=_stamp())
