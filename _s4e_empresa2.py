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
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)

# Salvar para inspecao
with open("/tmp/empresa_21609.html", "w") as f:
    f.write(page)

# Procurar por CNPJ em formatos variados
cnpj_patterns = [
    r'\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}',
    r'\d{14}',
]
for pat in cnpj_patterns:
    found = re.findall(pat, page)
    if found:
        print(f"CNPJ pattern {pat}: {found[:5]}")

# Procurar por situacao
for kw in ["situa", "creden", "ativo", "inativo", "bloque", "status", "CNPJ", "CNPJ/CPF"]:
    idxs = [m.start() for m in re.finditer(kw, page, re.I)]
    for i in idxs[:3]:
        snippet = re.sub(r'<[^>]+>', ' ', page[i:i+150])
        snippet = re.sub(r'\s+', ' ', snippet).strip()
        print(f"  [{kw}] ...{snippet}...")
        break

# Extrair todos os inputs com value
inputs = re.findall(r'<input[^>]*name="([^"]*)"[^>]*value="([^"]*)"', page, re.I)
print("\nInputs com valor:")
for name, val in inputs[:30]:
    if val and not name.startswith("__"):
        print(f"  {name} = {val[:80]}")
