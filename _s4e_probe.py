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
    raw, headers = s.post("/SYS/Login.aspx", inputs, timeout=60)
    return s

s = login()

targets = [
    "/SYS/Clinico/Relatorios/ControleOrcamento.aspx",
    "/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx",
    "/SYS/Cadastro/RelatorioCredenciamentos.aspx",
]

for path in targets:
    try:
        raw, headers = s.get(path, timeout=90)
        page = s4e._decode(raw, headers)
        print(f"\n{'='*70}\n=== {path} ({len(page)} chars) ===\n{'='*70}")
        # titulo da pagina
        title = re.search(r"<title>(.*?)</title>", page, re.I|re.S)
        print("TITULO:", (title.group(1).strip() if title else "?"))
        # inputs do form (filtros)
        inputs = s4e._parse_inputs(page)
        print("INPUTS principais:", {k:v for k,v in inputs.items() if not k.startswith("__") and k})
        # labels
        labels = re.findall(r"<label[^>]*>(.*?)</label>", page, re.I|re.S)
        labels = [re.sub(r"<[^>]+>", "", l).strip() for l in labels if re.sub(r"<[^>]+>", "", l).strip()]
        print("LABELS:", labels[:30])
        # botoes
        btns = re.findall(r'<input[^>]*type="submit"[^>]*value="([^"]*)"', page, re.I)
        btns += re.findall(r'<input[^>]*type="button"[^>]*value="([^"]*)"', page, re.I)
        print("BOTOES:", btns[:20])
    except Exception as e:
        print(f"ERRO {path}: {e}")
