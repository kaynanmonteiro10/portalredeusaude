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

def fetch(path, btn, extra):
    raw, headers = s.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = "01/01/2026"
    payload["TXT_DataFinal"] = "30/11/2026"
    payload[btn] = inputs.get(btn) or "Buscar"
    payload.update(extra)
    raw, headers = s.post(path, payload, timeout=300)
    return s4e._decode(raw, headers)

# Produtividade Fechada Sintetico
page = fetch("/SYS/Clinico/Pesquisa/ProdutividadeFechadaSintetico.aspx", "BTN_Buscar", {})
ths = re.findall(r'<th[^>]*>(.*?)</th>', page, re.I|re.S)
cleaned = [re.sub(r'<[^>]+>','',h).strip() for h in ths]
print("PRODUTIVIDADE FECHADA SINTETICO colunas:")
for i, c in enumerate(cleaned):
    if c:
        print(f"  [{i}] {c}")
# 3 primeiras linhas de dados
trs = re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
print("\nPrimeiras linhas de dados:")
for tr in trs[1:4]:
    tds = [re.sub(r'<[^>]+>','',x).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.I|re.S)]
    print("  ", " | ".join(tds[:15]))
