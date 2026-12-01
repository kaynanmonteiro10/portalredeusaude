import re, sys
import s4e_connector as s4e

CPF = "07341158301"
SENHA = "Kaynan11!"

def login():
    s = s4e.S4EHttp()
    raw, headers = s.get(s4e.LOGIN_PATH, timeout=45)
    inputs = s4e._parse_inputs(s4e._decode(raw, headers))
    inputs.update(CMB_Tipo="5", TXT_CPF=CPF, TXT_Senha=SENHA,
                  BTN_Avancar=inputs.get("BTN_Avancar") or "Avançar")
    raw, headers = s.post("/SYS/Login.aspx", inputs, timeout=60)
    page = s4e._decode(raw, headers)
    if s4e._looks_logged_out(page) or "TXT_CPF" in s4e._parse_inputs(page):
        print("FALHA LOGIN")
        sys.exit(1)
    return s

s = login()
print("LOGADO")

# Tentar a tela de faturamento / relatorios
paths = [
    "/SYS/Faturamento/RelatorioFaturamento.aspx",
    "/SYS/Inicio/Default.aspx",
]
for p in paths:
    try:
        raw, headers = s.get(p, timeout=60)
        page = s4e._decode(raw, headers)
        print(f"\n=== {p} ({len(page)} chars) ===")
        # extrair links
        links = re.findall(r'href="([^"]+)"', page, re.I)
        s4e_links = sorted(set(l for l in links if l.startswith("/SYS/")))
        for l in s4e_links[:80]:
            print("  ", l)
    except Exception as e:
        print(f"ERRO {p}: {e}")
