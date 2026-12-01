import re, time
from concurrent.futures import ThreadPoolExecutor, as_completed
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

def fetch_clinica(code):
    sess = s.clone()
    path = "/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx"
    raw, headers = sess.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = "01/01/2026"
    payload["TXT_DataFinal"] = "30/11/2026"
    payload["CMB_Filial"] = code
    payload["BTN_Buscar"] = "Buscar"
    raw, headers = sess.post(path, payload, timeout=120)
    page = s4e._decode(raw, headers)
    rows = re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
    return code, len(rows) - 2

# Testar 8 clinicas em paralelo
codigos = ["21609", "21600", "29145", "21573", "29341", "29442", "29398", "21485"]
t0 = time.time()
with ThreadPoolExecutor(max_workers=8) as pool:
    futures = {pool.submit(fetch_clinica, c): c for c in codigos}
    for f in as_completed(futures, timeout=120):
        code, n = f.result()
        print(f"  Clínica {code}: {n} procedimentos")
t1 = time.time()
print(f"\nTempo para 8 clínicas em paralelo: {t1-t0:.1f}s")
print(f"Estimativa para 512 clínicas (8 workers): {(t1-t0)/8*512/60:.1f} min")
