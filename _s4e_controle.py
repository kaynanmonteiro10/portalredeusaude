import re, csv, io
from collections import defaultdict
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

# Controle de Orcamento (CSV com todas as clinicas)
path = "/SYS/Clinico/Relatorios/ControleOrcamento.aspx"
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)
inputs = s4e._parse_inputs(page)
payload = dict(inputs)
payload["TXT_DataInicial"] = "01/01/2026"
payload["TXT_DataFinal"] = "30/11/2026"
payload["CMB_PrimeiroPagamentoPeriodo"] = "-1"
payload["BTN_Avancar"] = "Avançar"
raw, headers = s.post(path, payload, timeout=300)
page = s4e._decode(raw, headers)

print(f"Resposta: {len(page)} chars")
# Ver se e CSV
if page.startswith("codigoOrcamento"):
    lines = page.strip().split("\n")
    print(f"Total linhas CSV: {len(lines)}")
    print(f"Header: {lines[0]}")
    # agrupar por clinica
    clinicas = defaultdict(lambda: {"orc": set(), "proc": 0, "sem_pgto": 0})
    for line in lines[1:]:
        cols = line.split(";")
        if len(cols) < 12:
            continue
        clinica = cols[2].strip()
        orc = cols[0].strip()
        primeiro_pgto = cols[5].strip()
        valor_pago = cols[6].strip().replace(",", ".")
        try:
            vp = float(valor_pago) if valor_pago else 0
        except:
            vp = 0
        clinicas[clinica]["orc"].add(orc)
        clinicas[clinica]["proc"] += 1
        if primeiro_pgto.upper() != "S" or vp <= 0:
            clinicas[clinica]["sem_pgto"] += 1
    print(f"\nTotal clínicas: {len(clinicas)}")
    # mostrar as que tem sem_pgto > 0
    com_pendencia = [(c, d) for c, d in clinicas.items() if d["sem_pgto"] > 0]
    com_pendencia.sort(key=lambda x: -x[1]["sem_pgto"])
    print(f"Clínicas com guias sem pagamento: {len(com_pendencia)}")
    for c, d in com_pendencia[:15]:
        print(f"  {c}: {d['sem_pgto']} sem pgto / {d['proc']} total / {len(d['orc'])} orçamentos")
else:
    print("Nao e CSV. Primeiros 200 chars:")
    print(page[:200])
