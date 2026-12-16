import os
import uuid
from decimal import Decimal

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8000/graphql")
PASSWORD = "Demo1234!"
TEST_DATE = "2026-12-01"

SERIES_Q = """
query($id: ID!, $f: Date!, $t: Date!) {
  accountFinancialSeries(accountId: $id, fromDate: $f, toDate: $t) {
    accountName openingBalance closingBalance totalIncome totalExpense
    days { date income expense net balance }
  }
}"""
CREATE_M = """
mutation($a: ID!, $d: Date!, $t: String!, $m: String!, $k: String!) {
  createTransaction(accountId: $a, date: $d, type: $t, amount: $m, idempotencyKey: $k) { id amount type }
}"""


def gql(query, variables=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = requests.post(API_URL, json={"query": query, "variables": variables or {}},
                         headers=headers, timeout=20)
    return resp.json()


def login(email):
    body = gql("mutation($e:String!,$p:String!){ login(email:$e,password:$p){ token } }",
               {"e": email, "p": PASSWORD})
    assert "errors" not in body, body
    return body["data"]["login"]["token"]


def accounts_by_name(token):
    body = gql("{ accounts { id name } }", token=token)
    assert "errors" not in body, body
    return {a["name"]: a["id"] for a in body["data"]["accounts"]}


def series(token, account_id, start="2026-11-01", end="2026-11-07"):
    return gql(SERIES_Q, {"id": account_id, "f": start, "t": end}, token)


@pytest.fixture(scope="module")
def ana():
    return login("ana@empresa-a.test")


@pytest.fixture(scope="module")
def ana_accounts(ana):
    return accounts_by_name(ana)


def test_1_login_exitoso():
    token = login("ana@empresa-a.test")
    assert token
    body = gql("{ viewer { email role company { name } permissions } }", token=token)
    viewer = body["data"]["viewer"]
    assert viewer["email"] == "ana@empresa-a.test"
    assert viewer["role"] == "Administrador"
    assert viewer["company"]["name"] == "A"
    assert set(viewer["permissions"]) == {"accounts.read", "transactions.read", "transactions.write"}


def test_2_sin_token_no_autorizado():
    body = gql("{ accounts { id name } }")
    assert body["errors"][0]["message"] == "No autorizado"
    body = gql("{ accounts { id name } }", token="token-invalido")
    assert body["errors"][0]["message"] == "No autorizado"


def test_3_consulta_no_puede_escribir(ana_accounts):
    carlos = login("carlos@empresa-a.test")
    body = gql(CREATE_M, {"a": ana_accounts["Banco"], "d": TEST_DATE, "t": "INCOME",
                          "m": "10.00", "k": str(uuid.uuid4())}, carlos)
    assert body["errors"][0]["message"] == "Permiso insuficiente"


def test_4_aislamiento_por_empresa(ana, ana_accounts):
    beatriz = login("beatriz@empresa-b.test")
    b_accounts = accounts_by_name(beatriz)
    assert "Privada" in b_accounts
    assert "Banco" not in b_accounts
    assert "Privada" not in ana_accounts

    # Empresa A intenta leer la cuenta de B
    body = series(ana, b_accounts["Privada"])
    assert body["errors"][0]["message"] == "Cuenta no disponible"
    # ... y escribir en ella
    body = gql(CREATE_M, {"a": b_accounts["Privada"], "d": TEST_DATE, "t": "INCOME",
                          "m": "1.00", "k": str(uuid.uuid4())}, ana)
    assert body["errors"][0]["message"] == "Cuenta no disponible"
    # Empresa B intenta leer Banco
    body = series(beatriz, ana_accounts["Banco"])
    assert body["errors"][0]["message"] == "Cuenta no disponible"
    # Cuenta de B correcta
    ok = series(beatriz, b_accounts["Privada"])["data"]["accountFinancialSeries"]
    assert ok["openingBalance"] == "5000.00"
    assert ok["closingBalance"] == "7500.00"


def test_5_serie_banco(ana, ana_accounts):
    data = series(ana, ana_accounts["Banco"])["data"]["accountFinancialSeries"]
    assert data["openingBalance"] == "1200.00"
    assert data["closingBalance"] == "1450.00"
    assert len(data["days"]) == 7
    day3 = data["days"][2]
    assert day3["date"] == "2026-11-03"
    assert day3["income"] == "0.00" and day3["expense"] == "0.00" and day3["net"] == "0.00"
    assert day3["balance"] == "1400.00"


def test_6_caja_ahorro_cerrada(ana, ana_accounts):
    caja = series(ana, ana_accounts["Caja"])["data"]["accountFinancialSeries"]
    assert caja["openingBalance"] == "100.00"
    assert caja["closingBalance"] == "-50.00"

    ahorro = series(ana, ana_accounts["Ahorro"])["data"]["accountFinancialSeries"]
    assert ahorro["openingBalance"] == "0.00" and ahorro["closingBalance"] == "0.00"
    assert len(ahorro["days"]) == 7
    assert all(d["income"] == d["expense"] == d["net"] == d["balance"] == "0.00" for d in ahorro["days"])

    assert "Cerrada" not in ana_accounts
    # La cuenta Cerrada existe con id consecutivo a Ahorro (semilla); se prueba por id directo.
    ahorro_id = int(ana_accounts["Ahorro"])
    body = series(ana, str(ahorro_id + 1))
    assert body["errors"][0]["message"] == "Cuenta no disponible"
    # Cuenta inexistente
    body = series(ana, "999999")
    assert body["errors"][0]["message"] == "Cuenta no disponible"


def day_income(token, account_id):
    data = series(token, account_id, TEST_DATE, TEST_DATE)["data"]["accountFinancialSeries"]
    return Decimal(data["days"][0]["income"])


def test_7_idempotencia_mismos_datos(ana, ana_accounts):
    banco = ana_accounts["Banco"]
    key = str(uuid.uuid4())
    before = day_income(ana, banco)
    first = gql(CREATE_M, {"a": banco, "d": TEST_DATE, "t": "INCOME", "m": "25", "k": key}, ana)
    second = gql(CREATE_M, {"a": banco, "d": TEST_DATE, "t": "INCOME", "m": "25.00", "k": key}, ana)
    assert "errors" not in first, first
    assert "errors" not in second, second
    assert first["data"]["createTransaction"]["id"] == second["data"]["createTransaction"]["id"]
    assert first["data"]["createTransaction"]["amount"] == "25.00"
    # Una sola fila nueva
    assert day_income(ana, banco) - before == Decimal("25.00")


def test_8_idempotencia_otros_datos(ana, ana_accounts):
    banco = ana_accounts["Banco"]
    key = str(uuid.uuid4())
    first = gql(CREATE_M, {"a": banco, "d": TEST_DATE, "t": "INCOME", "m": "25.00", "k": key}, ana)
    assert "errors" not in first, first
    after_first = day_income(ana, banco)

    for variant in (
        {"m": "30.00", "t": "INCOME", "d": TEST_DATE, "a": banco},
        {"m": "25.00", "t": "EXPENSE", "d": TEST_DATE, "a": banco},
        {"m": "25.00", "t": "INCOME", "d": "2026-12-02", "a": banco},
        {"m": "25.00", "t": "INCOME", "d": TEST_DATE, "a": ana_accounts["Caja"]},
    ):
        body = gql(CREATE_M, {**variant, "k": key}, ana)
        assert "otros datos" in body["errors"][0]["message"]

    assert day_income(ana, banco) == after_first
    # Nada insertado en otras fechas/cuentas/tipos
    other_day = series(ana, banco, "2026-12-02", "2026-12-02")["data"]["accountFinancialSeries"]["days"][0]
    assert other_day["income"] == "0.00"
    caja = series(ana, ana_accounts["Caja"], TEST_DATE, TEST_DATE)["data"]["accountFinancialSeries"]["days"][0]
    assert caja["income"] == "0.00"
