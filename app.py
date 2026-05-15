import csv
import json
import os
import time
from datetime import datetime
from urllib.parse import urlencode

import pandas as pd
import requests
import streamlit as st

# ============================================================
# ⚙️ CONFIGURAÇÕES — PREENCHA AQUI ANTES DE SUBIR
# ============================================================
CLIENT_ID = "bc032f48941946d36993a5ba750c2300ee1bcc6d"
CLIENT_SECRET = "7120ad7aa0b3eaa06e38a78aae24c2fc7128a0fcdd2994b8a0b4a576f7d3"
ID_CONTA_FINANCEIRA = 0  # Coloque o ID da sua conta do Bling aqui

# Para o primeiro teste no seu computador, mantenha assim:
REDIRECT_URI = "http://localhost:8501/"

NOME_CATEGORIA = "Marketplace - ML"
AUTH_URL = "https://www.bling.com.br/Api/v3/oauth/authorize"
TOKEN_URL = "https://www.bling.com.br/Api/v3/oauth/token"
API_BASE = "https://www.bling.com.br/Api/v3"
TOKEN_FILE = ".bling_token.json"

COL_NUMERO_PEDIDO = "N° de venda"
COL_VALOR_LIQUIDO = "Valor liberado"
COL_DATA = "Data"
COL_TIPO = "Tipo de operação"
TIPO_LIBERACAO = "Liberação de pagamento"

st.set_page_config(page_title="Automação Bling x Mercado Livre", layout="wide")
st.title("📊 Automação de Baixa de Recebíveis — ML → Bling")

# ------------------------------------------------------------
# FUNÇÕES DE AUXÍLIO
# ------------------------------------------------------------


def salvar_token(token_data):
    with open(TOKEN_FILE, "w") as f:
        json.dump(token_data, f)


def carregar_token():
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            return json.load(f)
    return None


def token_expirado(token_data):
    return time.time() >= token_data.get("expires_at", 0) - 60


def renovar_token(token_data):
    try:
        resp = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": token_data["refresh_token"],
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
            },
        )
        resp.raise_for_status()
        novo = resp.json()
        novo["expires_at"] = time.time() + novo.get("expires_in", 3600)
        salvar_token(novo)
        return novo
    except Exception:
        return None


def headers_auth(token_data):
    return {
        "Authorization": f"Bearer {token_data['access_token']}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def listar_contas_financeiras(token_data):
    resp = requests.get(
        f"{API_BASE}/contas/financeiras", headers=headers_auth(token_data)
    )
    return resp.json().get("data", []) if resp.status_code == 200 else []


def buscar_id_categoria(token_data, nome):
    resp = requests.get(
        f"{API_BASE}/categorias/receitas-despesas",
        headers=headers_auth(token_data),
        params={"tipo": "R"},
    )
    if resp.status_code == 200:
        for cat in resp.json().get("data", []):
            if cat.get("descricao", "").strip().lower() == nome.strip().lower():
                return cat["id"]
    return None


def buscar_crs_em_aberto(token_data, id_categoria):
    crs = []
    pagina = 1
    while True:
        resp = requests.get(
            f"{API_BASE}/contas/receber",
            headers=headers_auth(token_data),
            params={
                "situacao": 1,
                "idCategoria": id_categoria,
                "pagina": pagina,
                "limite": 100,
            },
        )
        if resp.status_code != 200:
            break
        data = resp.json().get("data", [])
        if not data:
            break
        crs.extend(data)
        pagina += 1
        time.sleep(0.2)
    return crs


def dar_baixa(token_data, cr_id, valor_liquido, valor_bruto, data_pagamento):
    payload = {
        "valor": round(float(valor_liquido), 2),
        "dataPagamento": data_pagamento,
        "idContaFinanceira": int(ID_CONTA_FINANCEIRA),
    }
    desconto = round(float(valor_bruto) - float(valor_liquido), 2)
    if desconto > 0:
        payload["desconto"] = desconto

    resp = requests.post(
        f"{API_BASE}/contas/receber/{cr_id}/baixar",
        headers=headers_auth(token_data),
        json=payload,
    )
    return resp.status_code in (200, 201), resp


def limpar_valor(valor_str):
    v = str(valor_str).strip().replace("R$", "").strip()
    if "," in v and "." in v:
        v = v.replace(".", "").replace(",", ".")
    elif "," in v:
        v = v.replace(",", ".")
    return float(v)


def formatar_data_bling(data_str):
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(data_str.strip(), fmt).strftime(
                "%Y-%m-%d"
            )
        except ValueError:
            continue
    return data_str.strip()


def ler_csv_ml(uploaded_file):
    conteudo = uploaded_file.read().decode("utf-8-sig")
    delim = ";" if conteudo.count(";") > conteudo.count(",") else ","
    uploaded_file.seek(0)

    registros = []
    reader = csv.DictReader(conteudo.splitlines(), delimiter=delim)
    colunas = reader.fieldnames or []

    for linha in reader:
        if COL_TIPO in colunas:
            tipo = linha.get(COL_TIPO, "").strip()
            if tipo and TIPO_LIBERACAO.lower() not in tipo.lower():
                continue

        pedido = linha.get(COL_NUMERO_PEDIDO, "").strip()
        valor = linha.get(COL_VALOR_LIQUIDO, "").strip()
        data = linha.get(COL_DATA, "").strip()

        if not pedido or not valor:
            continue
        try:
            v = limpar_valor(valor)
            if v <= 0:
                continue
        except ValueError:
            continue

        registros.append(
            {
                "pedido": pedido,
                "valor_liquido": v,
                "data": formatar_data_bling(data),
            }
        )
    return registros


def casar_crs_com_liberacoes(crs_bling, liberacoes_ml):
    crs_disponiveis = list(crs_bling)
    pares = []
    for lib in liberacoes_ml:
        if not crs_disponiveis:
            break
        melhor = min(
            crs_disponiveis,
            key=lambda cr: abs(float(cr.get("valor", 0)) - lib["valor_liquido"]),
        )
        pares.append({"cr": melhor, "liberacao": lib})
        crs_disponiveis.remove(melhor)
    return pares


# ------------------------------------------------------------
# INTERFACE FLUXO
# ------------------------------------------------------------
query_params = st.query_params
if "code" in query_params:
    auth_code = query_params["code"]
    resp = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    if resp.status_code == 200:
        token_data = resp.json()
        token_data["expires_at"] = time.time() + token_data.get(
            "expires_in", 3600
        )
        salvar_token(token_data)
        st.success("✅ Autorizado com sucesso!")
        st.query_params.clear()

token_data = carregar_token()
if token_data and token_expirado(token_data):
    token_data = renovar_token(token_data)

if not token_data:
    params = urlencode(
        {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "state": "automacao_ml",
        }
    )
    auth_link = f"{AUTH_URL}?{params}"
    st.warning("⚠️ Conecte ao Bling primeiro.")
    st.markdown(
        f'<a href="{auth_link}" target="_self" style="padding: 10px 20px; background-color: #00A86B; color: white; text-decoration: none; border-radius: 5px; font-weight: bold;">🔐 Conectar ao Bling</a>',
        unsafe_allow_html=True,
    )
else:
    st.sidebar.success("🔗 Bling Conectado")
    with st.sidebar.expander("📋 Ver IDs das Contas"):
        if st.button("Listar Contas"):
            for c in listar_contas_financeiras(token_data):
                st.write(f"**ID:** {c['id']} — {c.get('descricao')}")

    uploaded_file = st.file_uploader(
        "Arraste o extrato CSV do Mercado Livre aqui", type=["csv"]
    )

    if uploaded_file and ID_CONTA_FINANCEIRA != 0:
        id_categoria = buscar_id_categoria(token_data, NOME_CATEGORIA)
        if id_categoria:
            crs_em_aberto = buscar_crs_em_aberto(token_data, id_categoria)
            liberacoes = ler_csv_ml(uploaded_file)

            if crs_em_aberto and liberacoes:
                pares = casar_crs_com_liberacoes(crs_em_aberto, liberacoes)
                dados_tabela = []
                for p in pares:
                    cr = p["cr"]
                    lib = p["liberacao"]
                    desconto = round(float(cr.get("valor", 0)) - lib["valor_liquido"], 2)
                    dados_tabela.append(
                        {
                            "ID Bling": cr.get("id"),
                            "Contato": cr.get("contato", {}).get("nome"),
                            "Valor CR": f"R$ {float(cr.get('valor', 0)):.2f}",
                            "Pedido ML": lib["pedido"],
                            "Valor Líquido (ML)": f"R$ {lib['valor_liquido']:.2f}",
                        }
                    )
                st.dataframe(pd.DataFrame(dados_tabela), use_container_width=True)

                if st.button("🚀 Confirmar e Baixar Tudo", type="primary"):
                    p_bar = st.progress(0)
                    for i, par in enumerate(pares):
                        dar_baixa(
                            token_data,
                            par["cr"]["id"],
                            par["liberacao"]["valor_liquido"],
                            par["cr"].get("valor", 0),
                            par["liberacao"]["data"],
                        )
                        p_bar.progress((i + 1) / len(pares))
                        time.sleep(0.2)
                    st.success("🎉 Baixas concluídas!")
    elif ID_CONTA_FINANCEIRA == 0:
        st.warning("⚠️ Insira o ID_CONTA_FINANCEIRA no código.")
