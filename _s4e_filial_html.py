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
raw, headers = s.get("/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx", timeout=90)
page = s4e._decode(raw, headers)

# Ver o HTML das primeiras opcoes do CMB_Filial
m = re.search(r'<select[^>]*name="CMB_Filial"[^>]*>(.*?)</select>', page, re.I|re.S)
if m:
    opts = re.findall(r'<option[^>]*>', m.group(1))[:3]
    for o in opts:
        print(o)
