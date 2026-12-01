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

# Todos os inputs e selects
print("=== TODOS OS CAMPOS DA PAGINA ===")
inputs = s4e._parse_inputs(page)
for k, v in inputs.items():
    print(f"  {k} = {repr(v)}")

# selects com todas as opcoes
print("\n=== SELECTS ===")
selects = re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', page, re.I|re.S)
for name, body in selects:
    opts = re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', body, re.I|re.S)
    print(f"  {name}:")
    for val, txt in opts:
        print(f"     {val} = {re.sub(r'<[^>]+>','',txt).strip()[:40]}")

# radios/checkboxes
print("\n=== RADIO/CHECKBOX ===")
for m in re.finditer(r'<input[^>]*type="(radio|checkbox)"[^>]*>', page, re.I):
    tag = m.group(0)
    name = re.search(r'name="([^"]*)"', tag)
    val = re.search(r'value="([^"]*)"', tag)
    checked = 'checked' in tag.lower()
    print(f"  {name.group(1) if name else '?'} = {val.group(1) if val else '?'}  {'CHECKED' if checked else ''}")
