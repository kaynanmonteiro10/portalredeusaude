import re
import s4e_connector as s4e

CPF = "07341158301"
SENHA = "Kaynan11!"

def login():
    s = s4e.S4EHttp()
    raw, headers = s.get(s4e.LOGIN_PATH, timeout=45)
    inputs = s4e._parse_inputs(s4e._decode(raw, headers))
    inputs.update(CMB_Tipo="5", TXT_CPF=CPF, TXT_Senha=SENHA,
                  BTN_Avancar=inputs.get("BTN_Avancar") or "Avançar")
    s.post("/SYS/Login.aspx", inputs, timeout=60)
    return s

s = login()

def dump_grid(path, btn, extra=None, ajax=False):
    raw, headers = s.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = "01/01/2026"
    payload["TXT_DataFinal"] = "30/11/2026"
    payload[btn] = inputs.get(btn) or "Buscar"
    if extra:
        payload.update(extra)
    if ajax:
        payload.update(__EVENTTARGET="", __EVENTARGUMENT="", __ASYNCPOST="true",
                       ScriptManager1="UpdatePanelGeral|" + btn)
        raw, headers = s.post_ajax(path, payload, timeout=300)
        page = s4e._decode(raw, headers)
    else:
        raw, headers = s.post(path, payload, timeout=300)
        page = s4e._decode(raw, headers)
    print(f"\n{'='*60}\n{path} -> {len(page)} chars\n{'='*60}")
    # procurar por GRD ou tabela
    tables = re.findall(r'<table[^>]*id="([^"]+)"[^>]*>', page, re.I)
    print("TABELAS:", tables[:20])
    # extrair o texto da primeira tabela de dados (cabeçalho)
    header_match = re.search(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
    # pegar todas as células do header
    headers_cells = re.findall(r'<th[^>]*>(.*?)</th>', page, re.I|re.S)
    if not headers_cells:
        headers_cells = re.findall(r'<td[^>]*>(.*?)</td>', page, re.I|re.S)[:30]
    cleaned = [re.sub(r'<[^>]+>', '', h).strip() for h in headers_cells]
    print("COLUNAS (primeiras 30 celulas):")
    for i, c in enumerate(cleaned[:30]):
        if c:
            print(f"  [{i}] {c}")
    # contar linhas de dados
    trs = re.findall(r'<tr[^>]*>', page)
    print(f"Total <tr>: {len(trs)}")
    return page

# Tentar o Acompanhamento de Orcamento
dump_grid("/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx", "BTN_Buscar")
# Tentar o Sintetico
dump_grid("/SYS/Clinico/Relatorios/ControleOrcamento.aspx", "BTN_Avancar")
