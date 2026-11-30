"""Módulo de acompanhamento de CCTs e ACTs integradas ao S4E.

Sincroniza Centros de Custo, Grupos de Empresa, empresas, vidas ativas,
entradas/saídas mensais e vendas do S4E, além de manter os dados de
assinatura, responsável e quem assinou editáveis no portal.
"""

import calendar
import json
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone

import s4e_connector as s4e
import s4e_usuarios
import s4e_vendas


_SYNC_LOCK = threading.Lock()
_SYNC_STATE = {
    "running": False,
    "message": "",
    "done": 0,
    "total": 0,
    "error": "",
    "lastSyncAt": "",
    "lastOk": None,
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"\s+", " ", text).strip().upper()
    return text


def _clean_company_name(value):
    text = str(value or "").strip()
    text = re.sub(r"^\d+\s*-\s*", "", text)
    return _norm(text)


def _extract_company_code(value):
    m = re.match(r"^\s*(\d+)\s*-\s*", str(value or ""))
    return m.group(1) if m else ""


def _money(value):
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().replace("R$", "").strip()
    if not text:
        return 0.0
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return 0.0


def _int(value):
    try:
        return int(re.sub(r"[^\d-]", "", str(value or "0")) or 0)
    except ValueError:
        return 0


def _detect_tipo(name, groups=()):
    joined = " ".join([_norm(name), *(_norm(g) for g in groups)])
    has_cct = bool(re.search(r"\bCCT\b", joined))
    has_act = bool(re.search(r"\bACT\b", joined))
    if has_cct and has_act:
        return "CCT/ACT"
    if has_cct:
        return "CCT"
    if has_act:
        return "ACT"
    if any(tok in joined for tok in ("SIND", "SEAC", "SEEAC", "FECOMERCIO", "SITIAL", "STIAPAR", "SEEDSIDER")):
        return "CCT"
    return "Outro"


def _is_test_cc(name):
    n = _norm(name)
    return "TESTE" in n


def ensure_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS cct_act_items (
            id TEXT PRIMARY KEY,
            nome TEXT NOT NULL,
            centro_custo_id TEXT NOT NULL DEFAULT '',
            centro_custo_nome TEXT NOT NULL DEFAULT '',
            grupos_json TEXT NOT NULL DEFAULT '[]',
            tipo TEXT NOT NULL DEFAULT 'CCT',
            assinada INTEGER NOT NULL DEFAULT 1,
            responsavel TEXT NOT NULL DEFAULT '',
            assinado_por TEXT NOT NULL DEFAULT '',
            data_assinatura TEXT NOT NULL DEFAULT '',
            observacoes TEXT NOT NULL DEFAULT '',
            empresas_total INTEGER NOT NULL DEFAULT 0,
            empresas_ativas INTEGER NOT NULL DEFAULT 0,
            vidas_ativas INTEGER NOT NULL DEFAULT 0,
            titulares_ativos INTEGER NOT NULL DEFAULT 0,
            dependentes_ativos INTEGER NOT NULL DEFAULT 0,
            vendas_total INTEGER NOT NULL DEFAULT 0,
            vendas_mes INTEGER NOT NULL DEFAULT 0,
            vidas_entradas_total INTEGER NOT NULL DEFAULT 0,
            vidas_saidas_total INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT ''
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS cct_act_grupos (
            grupo_nome TEXT PRIMARY KEY,
            grupo_codigo TEXT NOT NULL DEFAULT '',
            centro_custo_id TEXT NOT NULL DEFAULT '',
            centro_custo_nome TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL DEFAULT '',
            tipo TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS cct_act_companies (
            empresa_codigo TEXT PRIMARY KEY,
            empresa_nome TEXT NOT NULL,
            empresa_norm TEXT NOT NULL,
            centro_custo_id TEXT NOT NULL DEFAULT '',
            centro_custo_nome TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL DEFAULT '',
            tipo_empresa TEXT NOT NULL DEFAULT '',
            tipo_pagamento TEXT NOT NULL DEFAULT '',
            situacao TEXT NOT NULL DEFAULT '',
            tit INTEGER NOT NULL DEFAULT 0,
            dep INTEGER NOT NULL DEFAULT 0,
            total_vidas INTEGER NOT NULL DEFAULT 0,
            valor REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT ''
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_cct_comp_norm ON cct_act_companies(empresa_norm)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_cct_comp_item ON cct_act_companies(item_id)")
    db.execute(
        """CREATE TABLE IF NOT EXISTS cct_act_monthly (
            item_id TEXT NOT NULL,
            month TEXT NOT NULL,
            entradas INTEGER NOT NULL DEFAULT 0,
            saidas INTEGER NOT NULL DEFAULT 0,
            vendas INTEGER NOT NULL DEFAULT 0,
            vendas_canceladas INTEGER NOT NULL DEFAULT 0,
            valor_vendas REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (item_id, month)
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS cct_act_sync_months (
            kind TEXT NOT NULL,
            month TEXT NOT NULL,
            synced_at TEXT NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (kind, month)
        )"""
    )


def _set_state(**kwargs):
    _SYNC_STATE.update(kwargs)


def status():
    return dict(_SYNC_STATE)


def _fetch_centros_custo_e_empresas(session, progress):
    """Consulta RelatorioUsuarioCentroCusto.aspx para cada Centro de Custo do S4E."""
    path = "/SYS/Faturamento/RelatorioUsuarioCentroCusto.aspx"
    raw, headers = session.get(path, timeout=45)
    page = s4e._decode(raw, headers)
    if s4e._looks_logged_out(page) or "TXT_CPF" in s4e._parse_inputs(page):
        raise s4e.ConnectorError("Sessão do S4E expirou ao consultar Centros de Custo.")

    select_match = re.search(
        r'<select[^>]*name=["\']CMB_CentroCusto["\'][^>]*>(.*?)</select>',
        page,
        re.S | re.I,
    )
    if not select_match:
        raise s4e.ConnectorError("Lista de Centros de Custo não encontrada no S4E.")

    options = []
    for val, label in re.findall(r'<option[^>]*value=["\']([^"\']*)["\'][^>]*>(.*?)</option>', select_match.group(1), re.S | re.I):
        clean_label = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", label)).strip()
        if val and val != "-1" and clean_label:
            options.append((val.strip(), clean_label))

    centros = []
    companies = {}
    inputs = s4e._parse_inputs(page)
    total = len(options)

    for idx, (cc_id, cc_name) in enumerate(options, start=1):
        progress(f"Consultando Centro de Custo: {cc_name} ({idx}/{total})...", idx - 1, total)
        fields = dict(inputs)
        fields["CMB_CentroCusto"] = cc_id
        fields["BTN_Buscar"] = fields.get("BTN_Buscar") or "Buscar"
        raw_p, headers_p = session.post(path, fields, timeout=60)
        page_p = s4e._decode(raw_p, headers_p)
        inputs = s4e._parse_inputs(page_p) or inputs

        tables = s4e._parse_tables(page_p)
        target_rows = []
        for tbl in tables:
            if tbl and len(tbl[0]) >= 12 and _norm(tbl[0][0]) in ("CODIGO", "CÓDIGO") or (tbl and len(tbl[0]) >= 12 and "EMPRESA" in [_norm(c) for c in tbl[0]]):
                target_rows = tbl
                break

        emp_total = 0
        emp_ativas = 0
        tit_sum = 0
        dep_sum = 0
        vidas_sum = 0
        item_id = f"cc:{cc_id}"

        if target_rows and len(target_rows) > 1:
            header = [_norm(c) for c in target_rows[0]]
            col_idx = {h: i for i, h in enumerate(header)}

            def col(r, *names):
                for n in names:
                    i = col_idx.get(_norm(n))
                    if i is not None and i < len(r):
                        return str(r[i] or "").strip()
                return ""

            for row in target_rows[1:]:
                if not row or len(row) < 6:
                    continue
                code = col(row, "CODIGO", "CÓDIGO")
                emp_name = col(row, "EMPRESA")
                if not code or not code.isdigit():
                    continue
                sit = _norm(col(row, "SITUACAO", "SITUAÇÃO"))
                tit = _int(col(row, "TIT"))
                dep = _int(col(row, "DEP"))
                tot = _int(col(row, "TOTAL"))
                emp_total += 1
                if sit.startswith("ATIVO"):
                    emp_ativas += 1
                tit_sum += tit
                dep_sum += dep
                vidas_sum += tot
                companies[code] = {
                    "empresa_codigo": code,
                    "empresa_nome": emp_name,
                    "empresa_norm": _clean_company_name(emp_name),
                    "centro_custo_id": cc_id,
                    "centro_custo_nome": cc_name,
                    "item_id": item_id,
                    "tipo_empresa": col(row, "TIPO EMPRESA"),
                    "tipo_pagamento": col(row, "TIPO PAGAMENTO"),
                    "situacao": sit,
                    "tit": tit,
                    "dep": dep,
                    "total_vidas": tot,
                    "valor": _money(col(row, "VALOR")),
                }

        centros.append({
            "item_id": item_id,
            "cc_id": cc_id,
            "cc_name": cc_name,
            "empresas_total": emp_total,
            "empresas_ativas": emp_ativas,
            "titulares_ativos": tit_sum,
            "dependentes_ativos": dep_sum,
            "vidas_ativas": vidas_sum,
        })

    return centros, list(companies.values())


def _fetch_grupos(session):
    """Consulta todos os Grupos de Empresa via ContratosGRUPO.aspx -> BTN_GerarExcel."""
    path = "/SYS/Contratos/ContratosGRUPO.aspx"
    raw, headers = session.get(path, timeout=45)
    page = s4e._decode(raw, headers)
    fields = s4e._parse_inputs(page)
    fields["BTN_GerarExcel"] = fields.get("BTN_GerarExcel") or "Gerar Excel"
    raw_x, headers_x = session.post(path, fields, timeout=60)
    html_x = s4e._decode(raw_x, headers_x)
    tables = s4e._parse_tables(html_x)
    grupos = []
    for tbl in tables:
        if tbl and _norm(tbl[0][0]) == "GRUPO":
            for row in tbl[1:]:
                label = str(row[0] or "").strip()
                if not label or re.match(r"^[\d\s]+$", label):
                    continue
                m = re.match(r"^\((\d+)\)\s*-\s*(.+)$", label)
                code = m.group(1) if m else ""
                clean = m.group(2).strip() if m else label
                grupos.append({
                    "grupo_nome": label,
                    "grupo_clean": clean,
                    "grupo_codigo": code,
                    "tipo": _detect_tipo(clean),
                })
            break
    return grupos


def _match_grupo_to_cc(grupo, centros, companies):
    """Associa um Grupo do S4E ao Centro de Custo correspondente."""
    g_norm = _norm(grupo["grupo_clean"])
    g_tokens = set(re.findall(r"[A-Z0-9]+", g_norm)) - {"DE", "DA", "DO", "E", "CCT", "ACT", "MAIS", "SAUDE"}

    # 1. Match direto por nome exato ou substring
    best = None
    best_score = 0
    for cc in centros:
        if _is_test_cc(cc["cc_name"]):
            continue
        c_norm = _norm(cc["cc_name"])
        if g_norm == c_norm:
            return cc
        if c_norm in g_norm or g_norm in c_norm:
            score = len(min(c_norm, g_norm, key=len)) + 10
            if score > best_score:
                best_score = score
                best = cc
                continue
        c_tokens = set(re.findall(r"[A-Z0-9]+", c_norm)) - {"DE", "DA", "DO", "E", "CCT", "ACT", "SIND", "SINDICATO"}
        if g_tokens and c_tokens:
            overlap = g_tokens & c_tokens
            if overlap:
                score = sum(len(t) for t in overlap)
                if score > best_score:
                    best_score = score
                    best = cc

    if best and best_score >= 4:
        return best

    # 2. Fallback: busca nos tipos de pagamento das empresas
    for comp in companies:
        tp = _norm(comp.get("tipo_pagamento"))
        if g_norm and g_norm in tp:
            for cc in centros:
                if cc["cc_id"] == comp["centro_custo_id"]:
                    return cc
    return None


def _month_range(start_ym="2025-01"):
    today = date.today()
    cur_ym = today.strftime("%Y-%m")
    y, m = map(int, start_ym.split("-"))
    months = []
    while f"{y:04d}-{m:02d}" <= cur_ym:
        ym = f"{y:04d}-{m:02d}"
        last_day = calendar.monthrange(y, m)[1]
        d_start = date(y, m, 1)
        d_end = min(date(y, m, last_day), today)
        months.append((ym, d_start, d_end))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def _fetch_sales_window(session, d_start, d_end, progress):
    """Busca vendas de um período dividindo automaticamente se o S4E paginar."""
    try:
        res = s4e_vendas.fetch_sales(session, d_start, d_end, progress)
        return res.get("rows") or []
    except s4e.ConnectorError as exc:
        if "paginou" in str(exc).lower() and (d_end - d_start).days >= 1:
            mid = d_start + timedelta(days=(d_end - d_start).days // 2)
            left = _fetch_sales_window(session, d_start, mid, progress)
            right = _fetch_sales_window(session, mid + timedelta(days=1), d_end, progress)
            return left + right
        raise


def _resolve_item_id(company_name, centro_label, company_by_code, company_by_norm, cc_by_norm):
    code = _extract_company_code(company_name)
    if code and code in company_by_code:
        return company_by_code[code]
    cnorm = _clean_company_name(company_name)
    if cnorm and cnorm in company_by_norm:
        return company_by_norm[cnorm]
    cen = _norm(centro_label)
    if cen:
        if cen in cc_by_norm:
            return cc_by_norm[cen]
        for k, item_id in cc_by_norm.items():
            if k in cen or cen in k:
                return item_id
    return ""


def sync_from_s4e(db_factory, full_history=False):
    """Sincroniza Centros de Custo, Grupos, Vidas e Vendas a partir do S4E."""
    if not _SYNC_LOCK.acquire(blocking=False):
        return False
    try:
        _set_state(running=True, message="Conectando ao S4E...", done=0, total=100, error="")
        session = s4e.ensure_session()

        # 1. Centros de Custo e Empresas (com vidas ativas)
        def cc_progress(msg, d, t):
            pct = int(5 + (d / max(t, 1)) * 35)
            _set_state(message=msg, done=pct, total=100)

        centros, companies = _fetch_centros_custo_e_empresas(session, cc_progress)

        # 2. Grupos de Empresa
        _set_state(message="Buscando grupos de empresas no S4E...", done=42, total=100)
        grupos = _fetch_grupos(session)

        # Associa grupos aos centros de custo
        grupos_by_cc = {}
        mapped_grupos = []
        for g in grupos:
            cc = _match_grupo_to_cc(g, centros, companies)
            cc_id = cc["cc_id"] if cc else ""
            cc_name = cc["cc_name"] if cc else ""
            item_id = cc["item_id"] if cc else ""
            if item_id:
                grupos_by_cc.setdefault(item_id, []).append(g["grupo_nome"])
            mapped_grupos.append({
                "grupo_nome": g["grupo_nome"],
                "grupo_codigo": g["grupo_codigo"],
                "centro_custo_id": cc_id,
                "centro_custo_nome": cc_name,
                "item_id": item_id,
                "tipo": g["tipo"],
            })

        now = _now_iso()
        with db_factory() as db:
            ensure_schema(db)
            # Atualiza empresas
            for comp in companies:
                db.execute(
                    """INSERT INTO cct_act_companies(
                        empresa_codigo, empresa_nome, empresa_norm, centro_custo_id, centro_custo_nome,
                        item_id, tipo_empresa, tipo_pagamento, situacao, tit, dep, total_vidas, valor, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(empresa_codigo) DO UPDATE SET
                        empresa_nome=excluded.empresa_nome, empresa_norm=excluded.empresa_norm,
                        centro_custo_id=excluded.centro_custo_id, centro_custo_nome=excluded.centro_custo_nome,
                        item_id=excluded.item_id, tipo_empresa=excluded.tipo_empresa,
                        tipo_pagamento=excluded.tipo_pagamento, situacao=excluded.situacao,
                        tit=excluded.tit, dep=excluded.dep, total_vidas=excluded.total_vidas,
                        valor=excluded.valor, updated_at=excluded.updated_at""",
                    (
                        comp["empresa_codigo"], comp["empresa_nome"], comp["empresa_norm"],
                        comp["centro_custo_id"], comp["centro_custo_nome"], comp["item_id"],
                        comp["tipo_empresa"], comp["tipo_pagamento"], comp["situacao"],
                        comp["tit"], comp["dep"], comp["total_vidas"], comp["valor"], now,
                    ),
                )

            # Atualiza grupos
            for mg in mapped_grupos:
                db.execute(
                    """INSERT INTO cct_act_grupos(grupo_nome, grupo_codigo, centro_custo_id, centro_custo_nome, item_id, tipo, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(grupo_nome) DO UPDATE SET
                        grupo_codigo=excluded.grupo_codigo, centro_custo_id=excluded.centro_custo_id,
                        centro_custo_nome=excluded.centro_custo_nome, item_id=excluded.item_id,
                        tipo=excluded.tipo, updated_at=excluded.updated_at""",
                    (mg["grupo_nome"], mg["grupo_codigo"], mg["centro_custo_id"], mg["centro_custo_nome"], mg["item_id"], mg["tipo"], now),
                )

            # Atualiza centros de custo (preservando dados manuais: responsavel, assinado_por, data_assinatura, assinada, observacoes)
            for cc in centros:
                if _is_test_cc(cc["cc_name"]):
                    continue
                g_list = sorted(set(grupos_by_cc.get(cc["item_id"], [])))
                tipo_auto = _detect_tipo(cc["cc_name"], g_list)
                db.execute(
                    """INSERT INTO cct_act_items(
                        id, nome, centro_custo_id, centro_custo_nome, grupos_json, tipo, assinada,
                        empresas_total, empresas_ativas, vidas_ativas, titulares_ativos, dependentes_ativos, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        centro_custo_id=excluded.centro_custo_id,
                        centro_custo_nome=excluded.centro_custo_nome,
                        grupos_json=excluded.grupos_json,
                        empresas_total=excluded.empresas_total,
                        empresas_ativas=excluded.empresas_ativas,
                        vidas_ativas=excluded.vidas_ativas,
                        titulares_ativos=excluded.titulares_ativos,
                        dependentes_ativos=excluded.dependentes_ativos,
                        updated_at=excluded.updated_at""",
                    (
                        cc["item_id"], cc["cc_name"], cc["cc_id"], cc["cc_name"],
                        json.dumps(g_list, ensure_ascii=False), tipo_auto,
                        cc["empresas_total"], cc["empresas_ativas"], cc["vidas_ativas"],
                        cc["titulares_ativos"], cc["dependentes_ativos"], now,
                    ),
                )
            db.commit()

            company_by_code = {r["empresa_codigo"]: r["item_id"] for r in db.execute("SELECT empresa_codigo, item_id FROM cct_act_companies")}
            company_by_norm = {r["empresa_norm"]: r["item_id"] for r in db.execute("SELECT empresa_norm, item_id FROM cct_act_companies") if r["empresa_norm"]}
            cc_by_norm = {_norm(r["centro_custo_nome"]): r["id"] for r in db.execute("SELECT id, centro_custo_nome FROM cct_act_items")}

            synced_vidas = {r["month"] for r in db.execute("SELECT month FROM cct_act_sync_months WHERE kind='vidas'")}
            synced_vendas = {r["month"] for r in db.execute("SELECT month FROM cct_act_sync_months WHERE kind='vendas'")}

        # 3. Vidas entradas e saídas mês a mês
        months = _month_range("2025-01")
        cur_ym = date.today().strftime("%Y-%m")
        prev_ym = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        vidas_to_sync = [
            (ym, d0, d1) for ym, d0, d1 in months
            if full_history or ym not in synced_vidas or ym in (cur_ym, prev_ym)
        ]

        for idx, (ym, d0, d1) in enumerate(vidas_to_sync, start=1):
            pct = int(45 + (idx / max(len(vidas_to_sync), 1)) * 25)
            _set_state(message=f"Consultando vidas de {ym} no S4E ({idx}/{len(vidas_to_sync)})...", done=pct, total=100)
            try:
                res = s4e_usuarios.fetch_users(session, d0, d1, escopo="all")
                rows = res.get("rows") or []
            except s4e.ConnectorError as exc:
                if "não retornou usuários" in str(exc).lower():
                    rows = []
                else:
                    raise

            counts = {}
            for row in rows:
                item_id = _resolve_item_id(row.get("empresa"), row.get("centro"), company_by_code, company_by_norm, cc_by_norm)
                if not item_id:
                    continue
                bucket = counts.setdefault(item_id, [0, 0])
                if str(row.get("situacao") or "").upper() == "ATIVO":
                    bucket[0] += 1
                else:
                    bucket[1] += 1

            with db_factory() as db:
                db.execute("UPDATE cct_act_monthly SET entradas=0, saidas=0 WHERE month=?", (ym,))
                for item_id, (ent, sai) in counts.items():
                    db.execute(
                        """INSERT INTO cct_act_monthly(item_id, month, entradas, saidas)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(item_id, month) DO UPDATE SET entradas=excluded.entradas, saidas=excluded.saidas""",
                        (item_id, ym, ent, sai),
                    )
                db.execute(
                    """INSERT INTO cct_act_sync_months(kind, month, synced_at, row_count)
                    VALUES ('vidas', ?, ?, ?)
                    ON CONFLICT(kind, month) DO UPDATE SET synced_at=excluded.synced_at, row_count=excluded.row_count""",
                    (ym, _now_iso(), len(rows)),
                )
                db.commit()

        # 4. Vendas mês a mês
        vendas_to_sync = [
            (ym, d0, d1) for ym, d0, d1 in months
            if full_history or ym not in synced_vendas or ym in (cur_ym, prev_ym)
        ]

        for idx, (ym, d0, d1) in enumerate(vendas_to_sync, start=1):
            pct = int(72 + (idx / max(len(vendas_to_sync), 1)) * 25)
            _set_state(message=f"Consultando vendas de {ym} no S4E ({idx}/{len(vendas_to_sync)})...", done=pct, total=100)
            try:
                rows = _fetch_sales_window(session, d0, d1, lambda *_: None)
            except s4e.ConnectorError:
                rows = []

            vcounts = {}
            for row in rows:
                item_id = _resolve_item_id(row.get("company"), row.get("team"), company_by_code, company_by_norm, cc_by_norm)
                if not item_id:
                    continue
                bucket = vcounts.setdefault(item_id, [0, 0, 0.0])
                if row.get("kind") == "cancelled":
                    bucket[1] += 1
                else:
                    bucket[0] += 1
                    bucket[2] += _money(row.get("value"))

            with db_factory() as db:
                db.execute("UPDATE cct_act_monthly SET vendas=0, vendas_canceladas=0, valor_vendas=0 WHERE month=?", (ym,))
                for item_id, (vnd, canc, val) in vcounts.items():
                    db.execute(
                        """INSERT INTO cct_act_monthly(item_id, month, vendas, vendas_canceladas, valor_vendas)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(item_id, month) DO UPDATE SET
                            vendas=excluded.vendas, vendas_canceladas=excluded.vendas_canceladas, valor_vendas=excluded.valor_vendas""",
                        (item_id, ym, vnd, canc, round(val, 2)),
                    )
                db.execute(
                    """INSERT INTO cct_act_sync_months(kind, month, synced_at, row_count)
                    VALUES ('vendas', ?, ?, ?)
                    ON CONFLICT(kind, month) DO UPDATE SET synced_at=excluded.synced_at, row_count=excluded.row_count""",
                    (ym, _now_iso(), len(rows)),
                )
                db.commit()

        # 5. Recalcula totais consolidados em cct_act_items
        with db_factory() as db:
            totals = {
                r["item_id"]: r
                for r in db.execute(
                    """SELECT item_id,
                              COALESCE(SUM(entradas), 0) AS ent,
                              COALESCE(SUM(saidas), 0) AS sai,
                              COALESCE(SUM(vendas), 0) AS vnd,
                              COALESCE(SUM(CASE WHEN month = ? THEN vendas ELSE 0 END), 0) AS vnd_mes
                       FROM cct_act_monthly
                       GROUP BY item_id""",
                    (cur_ym,),
                )
            }
            for row in db.execute("SELECT id FROM cct_act_items").fetchall():
                t = totals.get(row["id"])
                db.execute(
                    """UPDATE cct_act_items
                       SET vendas_total=?, vendas_mes=?, vidas_entradas_total=?, vidas_saidas_total=?
                       WHERE id=?""",
                    (
                        int(t["vnd"]) if t else 0,
                        int(t["vnd_mes"]) if t else 0,
                        int(t["ent"]) if t else 0,
                        int(t["sai"]) if t else 0,
                        row["id"],
                    ),
                )
            db.commit()

        _set_state(
            running=False,
            message="Sincronização concluída com o S4E.",
            done=100,
            total=100,
            error="",
            lastSyncAt=_now_iso(),
            lastOk=True,
        )
        return True
    except Exception as exc:
        _set_state(
            running=False,
            message="Falha na sincronização com o S4E.",
            error=str(exc),
            lastSyncAt=_now_iso(),
            lastOk=False,
        )
        return False
    finally:
        _SYNC_LOCK.release()


def start_sync_async(db_factory, full_history=False):
    if _SYNC_STATE["running"]:
        return False
    t = threading.Thread(
        target=sync_from_s4e,
        args=(db_factory, full_history),
        name="cct-act-sync",
        daemon=True,
    )
    t.start()
    return True


def overview(db, month_filter=""):
    ensure_schema(db)
    cur_ym = month_filter or date.today().strftime("%Y-%m")

    items = []
    for r in db.execute("SELECT * FROM cct_act_items ORDER BY vidas_ativas DESC, nome COLLATE NOCASE").fetchall():
        grupos = []
        try:
            grupos = json.loads(r["grupos_json"] or "[]")
        except (TypeError, ValueError):
            grupos = []
        items.append({
            "id": r["id"],
            "nome": r["nome"],
            "centroCustoId": r["centro_custo_id"],
            "centroCustoNome": r["centro_custo_nome"],
            "grupos": grupos,
            "tipo": r["tipo"],
            "assinada": bool(r["assinada"]),
            "responsavel": r["responsavel"],
            "assinadoPor": r["assinado_por"],
            "dataAssinatura": r["data_assinatura"],
            "observacoes": r["observacoes"],
            "empresasTotal": r["empresas_total"],
            "empresasAtivas": r["empresas_ativas"],
            "vidasAtivas": r["vidas_ativas"],
            "titularesAtivos": r["titulares_ativos"],
            "dependentesAtivos": r["dependentes_ativos"],
            "vendasTotal": r["vendas_total"],
            "vendasMes": r["vendas_mes"],
            "vidasEntradasTotal": r["vidas_entradas_total"],
            "vidasSaidasTotal": r["vidas_saidas_total"],
            "semVidas": r["vidas_ativas"] == 0,
            "updatedAt": r["updated_at"],
        })

    monthly_rows = [
        dict(r)
        for r in db.execute(
            """SELECT month,
                      COALESCE(SUM(entradas), 0) AS entradas,
                      COALESCE(SUM(saidas), 0) AS saidas,
                      COALESCE(SUM(vendas), 0) AS vendas,
                      COALESCE(SUM(vendas_canceladas), 0) AS vendasCanceladas,
                      COALESCE(SUM(valor_vendas), 0) AS valorVendas
               FROM cct_act_monthly
               GROUP BY month
               ORDER BY month DESC"""
        ).fetchall()
    ]

    item_monthly = {}
    for r in db.execute("SELECT * FROM cct_act_monthly ORDER BY month DESC").fetchall():
        item_monthly.setdefault(r["item_id"], []).append({
            "month": r["month"],
            "entradas": r["entradas"],
            "saidas": r["saidas"],
            "vendas": r["vendas"],
            "vendasCanceladas": r["vendas_canceladas"],
            "valorVendas": r["valor_vendas"],
        })

    for it in items:
        it["monthly"] = item_monthly.get(it["id"], [])
        m_cur = next((m for m in it["monthly"] if m["month"] == cur_ym), None)
        it["entradasMes"] = m_cur["entradas"] if m_cur else 0
        it["saidasMes"] = m_cur["saidas"] if m_cur else 0
        if month_filter:
            it["vendasMes"] = m_cur["vendas"] if m_cur else 0

    grupos_list = [
        dict(r)
        for r in db.execute("SELECT * FROM cct_act_grupos ORDER BY grupo_nome COLLATE NOCASE").fetchall()
    ]

    summary = {
        "totalRegistros": len(items),
        "totalAssinadas": sum(1 for i in items if i["assinada"]),
        "totalCct": sum(1 for i in items if "CCT" in i["tipo"] and i["assinada"]),
        "totalAct": sum(1 for i in items if "ACT" in i["tipo"] and i["assinada"]),
        "semVidasCount": sum(1 for i in items if i["semVidas"]),
        "vidasAtivasTotal": sum(i["vidasAtivas"] for i in items),
        "vendasTotal": sum(i["vendasTotal"] for i in items),
        "vendasMes": sum(i["vendasMes"] for i in items),
        "entradasTotal": sum(i["vidasEntradasTotal"] for i in items),
        "saidasTotal": sum(i["vidasSaidasTotal"] for i in items),
        "gruposTotal": len(grupos_list),
        "selectedMonth": cur_ym,
    }

    return {
        "summary": summary,
        "items": items,
        "monthly": monthly_rows,
        "grupos": grupos_list,
        "sync": status(),
    }


def update_item(db, item_id, payload):
    ensure_schema(db)
    row = db.execute("SELECT * FROM cct_act_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise ValueError("CCT/ACT não encontrada.")
    tipo = str(payload.get("tipo") or row["tipo"]).strip()
    if tipo not in ("CCT", "ACT", "CCT/ACT", "Outro"):
        tipo = row["tipo"]
    assinada = 1 if payload.get("assinada", bool(row["assinada"])) else 0
    responsavel = str(payload.get("responsavel", row["responsavel"]) or "").strip()[:120]
    assinado_por = str(payload.get("assinadoPor", row["assinado_por"]) or "").strip()[:120]
    data_assinatura = str(payload.get("dataAssinatura", row["data_assinatura"]) or "").strip()[:20]
    observacoes = str(payload.get("observacoes", row["observacoes"]) or "").strip()[:500]
    nome = str(payload.get("nome", row["nome"]) or row["nome"]).strip()[:150]

    db.execute(
        """UPDATE cct_act_items
           SET nome=?, tipo=?, assinada=?, responsavel=?, assinado_por=?, data_assinatura=?, observacoes=?, updated_at=?
           WHERE id=?""",
        (nome, tipo, assinada, responsavel, assinado_por, data_assinatura, observacoes, _now_iso(), item_id),
    )
    db.commit()


def scheduler(db_factory, interval_seconds=7200):
    """Automação em segundo plano: mantém CCTs/ACTs, vidas e vendas sincronizadas com o S4E."""
    time.sleep(30)
    while True:
        try:
            with db_factory() as db:
                ensure_schema(db)
                count = db.execute("SELECT COUNT(*) FROM cct_act_items").fetchone()[0]
            if count == 0 or not _SYNC_STATE["lastSyncAt"]:
                sync_from_s4e(db_factory, full_history=False)
            else:
                sync_from_s4e(db_factory, full_history=False)
        except Exception as exc:
            _set_state(running=False, error=str(exc), lastOk=False)
        time.sleep(interval_seconds)
