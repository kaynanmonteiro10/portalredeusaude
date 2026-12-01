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

# 1. Testar 16 workers com 16 clinicas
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

codigos = ["21609","21600","29145","21573","29341","29442","29398","21485",
           "29285","29416","21500","21519","29219","21637","21636","21647"]
t0 = time.time()
with ThreadPoolExecutor(max_workers=16) as pool:
    futures = {pool.submit(fetch_clinica, c): c for c in codigos}
    for f in as_completed(futures, timeout=180):
        code, n = f.result()
        print(f"  {code}: {n} proc")
t1 = time.time()
print(f"16 clínicas/16 workers: {t1-t0:.1f}s -> estimativa 512: {(t1-t0)/16*512/60:.1f} min")

# 2. Testar Relatorio de Credenciamentos para obter CNPJ e situacao
print("\n=== RELATORIO CREDENCIAMENTOS ===")
raw, headers = s.get("/SYS/Cadastro/RelatorioCredenciamentos.aspx", timeout=90)
page = s4e._decode(raw, headers)
inputs = s4e._parse_inputs(page)
print("Inputs:", {k:v for k,v in inputs.items() if not k.startswith("__")})
# tentar buscar
payload = dict(inputs)
payload["TXT_DataInicial"] = "01/01/2020"
payload["TXT_DataFinal"] = "30/11/2026"
payload["BTN_Buscar"] = inputs.get("BTN_Buscar") or "Buscar"
raw, headers = s.post("/SYS/Cadastro/RelatorioCredenciamentos.aspx", payload, timeout=180)
page = s4e._decode(raw, headers)
rows = re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.I|re.S)
print(f"Linhas: {len(rows)}")
for tr in rows[:4]:
    cells = [re.sub(r'<[^>]+>','',c).strip() for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.I|re.S)]
    print("  ", cells[:12])
