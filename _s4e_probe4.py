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

# Controle de Orcamento (Sintetico)
path = "/SYS/Clinico/Relatorios/ControleOrcamento.aspx"
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)
inputs = s4e._parse_inputs(page)
payload = dict(inputs)
payload["TXT_DataInicial"] = "01/01/2026"
payload["TXT_DataFinal"] = "30/11/2026"
payload["CMB_PrimeiroPagamentoPeriodo"] = "-1"
payload["BTN_Avancar"] = "Avançar"
raw, headers = s.post(path, payload, timeout=300)
page = s4e._decode(raw, headers)
print(f"POST ControleOrcamento -> {len(page)} chars")

# salvar pagina
with open("/tmp/controle_orcamento.html", "w") as f:
    f.write(page)

# procurar tabela com dados
grid_match = re.search(r'<table[^>]*id="([^"]*GRID[^"]*)"', page, re.I)
print("Tabela ID:", grid_match.group(1) if grid_match else "nenhuma GRID")

# extrair headers
ths = re.findall(r'<th[^>]*>(.*?)</th>', page, re.I|re.S)
print("HEADERS (<th>):")
for i, h in enumerate(ths[:40]):
    txt = re.sub(r'<[^>]+>', '', h).strip()
    if txt:
        print(f"  [{i}] {txt}")

# se nao houver th, pegar as primeiras td's
if not ths:
    tds = re.findall(r'<td[^>]*>(.*?)</td>', page, re.I|re.S)
    print("PRIMEIRAS <td>:")
    for i, h in enumerate(tds[:40]):
        txt = re.sub(r'<[^>]+>', '', h).strip()
        if txt:
            print(f"  [{i}] {txt}")

# contar linhas
trs = re.findall(r'<tr', page)
print(f"Total <tr: {len(trs)}")
