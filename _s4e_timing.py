import re, time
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
selects = re.findall(r'<select[^>]*name="CMB_Filial"[^>]*>(.*?)</select>', page, re.I|re.S)
opts = re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', selects[0], re.I|re.S)
clinicas = [(v, re.sub(r'<[^>]+>','',t).strip()) for v, t in opts if v != "-1"]
print(f"Total de clínicas no CMB_Filial: {len(clinicas)}")

# Testar tempo de uma consulta
t0 = time.time()
inputs = s4e._parse_inputs(page)
payload = dict(inputs)
payload["TXT_DataInicial"] = "01/01/2026"
payload["TXT_DataFinal"] = "30/11/2026"
payload["CMB_Filial"] = clinicas[0][0]
payload["BTN_Buscar"] = "Buscar"
raw, headers = s.post(path, payload, timeout=300)
t1 = time.time()
print(f"Tempo por clínica: {t1-t0:.1f}s")
print(f"Estimativa total ({len(clinicas)} clínicas): {(t1-t0)*len(clinicas)/60:.1f} min")
