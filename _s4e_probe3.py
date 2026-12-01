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

for path in ["/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx",
             "/SYS/Clinico/Relatorios/ControleOrcamento.aspx"]:
    raw, headers = s.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    print(f"\n{'='*60}\n{path}\n{'='*60}")
    inputs = s4e._parse_inputs(page)
    for k, v in inputs.items():
        if k.startswith("__"):
            continue
        print(f"  INPUT {k} = {repr(v)}")
    # selects/options
    selects = re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', page, re.I|re.S)
    for name, body in selects:
        opts = re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', body, re.I|re.S)
        print(f"  SELECT {name}: {[(o[0], re.sub(r'<[^>]+>','',o[1]).strip()[:30]) for o in opts[:15]]}")
