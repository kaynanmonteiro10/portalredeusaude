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
code = "21609"
path = f"/SYS/Consultas/ConsultaGeralEmpresa.aspx?operacao=4&tipo=3&origem_info=3&codigo={code}&TXT_BuscaNome=&CMB_grupo=&TXT_BuscaCodigo=&TXT_NRCGC="

# GET
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)
inputs = s4e._parse_inputs(page)

# POST forçando carregamento (mesma pagina com evento vazio)
payload = dict(inputs)
raw, headers = s.post(path, payload, timeout=90)
page = s4e._decode(raw, headers)

# Procurar CNPJ e razao social em todo o HTML
for kw in ["CNPJ", "Raz", "Social", "Situa", "creden", "24.100.554"]:
    matches = list(re.finditer(kw, page, re.I))
    for m in matches[:2]:
        snippet = re.sub(r'<[^>]+>', ' ', page[m.start()-20:m.start()+120])
        snippet = re.sub(r'\s+', ' ', snippet).strip()
        print(f"[{kw}] {snippet}")
        break
