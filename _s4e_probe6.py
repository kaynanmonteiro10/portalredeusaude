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

def try_post(path, btn, extra):
    raw, headers = s.get(path, timeout=90)
    page = s4e._decode(raw, headers)
    inputs = s4e._parse_inputs(page)
    payload = dict(inputs)
    payload["TXT_DataInicial"] = "01/01/2026"
    payload["TXT_DataFinal"] = "30/11/2026"
    payload[btn] = inputs.get(btn) or "Buscar"
    payload.update(extra)
    try:
        raw, headers = s.post(path, payload, timeout=300)
        page = s4e._decode(raw, headers)
    except Exception as e:
        return f"ERRO: {e}"
    # se vier CSV (pequeno, com ponto-e-virgula)
    if page.startswith("codigoOrcamento") or ";" in page[:200] and "<html" not in page.lower()[:200]:
        return f"CSV retornado ({len(page)} chars):\n" + page[:500]
    ths = re.findall(r'<th[^>]*>(.*?)</th>', page, re.I|re.S)
    cleaned = [re.sub(r'<[^>]+>','',h).strip() for h in ths if re.sub(r'<[^>]+>','',h).strip()]
    if cleaned:
        return f"HTML ({len(page)} chars). Colunas: {cleaned[:30]}"
    return f"HTML ({len(page)} chars). Sem <th>. Primeiro texto: {re.sub(r'<[^>]+>','',page)[:300].strip()}"

print("== Acompanhamento Orcamento (filial todas) ==")
print(try_post("/SYS/Clinico/Orcamento/RelatorioAcompanhamentoOrcamento.aspx", "BTN_Buscar",
               {"CMB_Filial": "-1"}))

print("\n== Produtividade Fechada Sintetico ==")
print(try_post("/SYS/Clinico/Pesquisa/ProdutividadeFechadaSintetico.aspx", "BTN_Buscar", {}))
