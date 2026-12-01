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
path = "/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx"

def busca(filial, start="01/01/2026", end="30/11/2026"):
    raw, headers = s.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = start
    payload["TXT_DataFinal"] = end
    payload["CMB_Filial"] = filial
    payload["BTN_Buscar"] = "Buscar"
    raw, headers = s.post(path, payload, timeout=300)
    page = s4e._decode(raw, headers)
    # extrair alert de erro
    alert = re.search(r"alert\('([^']*)'\)", page)
    if alert:
        return f"ALERTA: {alert.group(1)}"
    # ver se tem tabela
    table = re.search(r'<table[^>]*id="([^"]*GRID[^"]*)"', page, re.I)
    if table:
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
        first = [re.sub(r'<[^>]+>','',x).strip() for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', rows[0], re.I|re.S)]
        return f"TABELA {table.group(1)} com {len(rows)} linhas. Header: {first[:20]}"
    return f"Sem tabela. ({len(page)} chars). Trecho: {re.sub(r'<[^>]+>',' ',page)[:200].strip()}"

print("Filial 21609 (LABORATORIO MAURILIO):")
print(busca("21609"))
print("\nFilial -1 (todas):")
print(busca("-1"))
