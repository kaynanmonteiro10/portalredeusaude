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

# Consulta Geral de Empresa para a clinica 21609
code = "21609"
path = f"/SYS/Consultas/ConsultaGeralEmpresa.aspx?operacao=4&tipo=3&origem_info=3&codigo={code}&TXT_BuscaNome=&CMB_grupo=&TXT_BuscaCodigo=&TXT_NRCGC="
raw, headers = s.get(path, timeout=90)
page = s4e._decode(raw, headers)
print(f"Pagina: {len(page)} chars")

# Extrair CNPJ
cnpj_match = re.search(r'(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})', page)
print("CNPJ:", cnpj_match.group(1) if cnpj_match else "nao encontrado")

# Extrair situacao/credenciamento
situacao_match = re.search(r'(?:Situa[çc][ãa]o|Credenciamento|Status)[^<]*</[^>]+>\s*<[^>]+>([^<]+)<', page, re.I)
print("Situação:", situacao_match.group(1).strip() if situacao_match else "nao encontrado")

# Extrair todos os campos com label
labels = re.findall(r'<span[^>]*>([^<]+)</span>\s*</td>\s*<td[^>]*>([^<]*)</td>', page, re.I)
print("\nCampos encontrados:")
for label, value in labels[:40]:
    label = label.strip().rstrip(":")
    value = value.strip()
    if label and value:
        print(f"  {label}: {value}")

# Contatos
contatos = s4e.parse_contacts(page)
print("\nContatos:", contatos)
