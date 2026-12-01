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

# Listar TODOS os links do menu que mencionam "guia", "pedido", "pagamento", "orcamento"
raw, headers = s.get("/SYS/Faturamento/RelatorioFaturamento.aspx", timeout=60)
page = s4e._decode(raw, headers)
links = re.findall(r'href="([^"]+)"', page, re.I)
keywords = ["guia", "pedido", "pagamento", "orcamento", "sintet", "controle"]
print("LINKS relevantes no menu:")
for l in sorted(set(links)):
    low = l.lower()
    if any(k in low for k in keywords):
        # obter o texto do link
        m = re.search(r'href="'+re.escape(l)+r'"[^>]*>([^<]+)<', page, re.I)
        txt = m.group(1).strip() if m else ""
        print(f"  {l}  [{txt}]")
