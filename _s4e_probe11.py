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
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)
inputs = s4e._parse_inputs(page)
payload = dict(inputs)
payload["TXT_DataInicial"] = "01/01/2026"
payload["TXT_DataFinal"] = "30/11/2026"
payload["CMB_Filial"] = "21609"
payload["BTN_Buscar"] = "Buscar"
raw, headers = s.post(path, payload, timeout=300)
page = s4e._decode(raw, headers)

rows = re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
print(f"Total <tr: {len(rows)}")
for i, tr in enumerate(rows[:12]):
    cells = re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.I|re.S)
    vals = [re.sub(r'<[^>]+>','',c).strip() for c in cells]
    print(f"R{i}: {vals}")
