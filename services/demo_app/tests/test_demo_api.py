from decimal import Decimal

from fastapi.testclient import TestClient


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_list_companies_with_paging(client: TestClient) -> None:
    first_page = client.get("/api/companies", params={"limit": 3}).json()
    second_page = client.get("/api/companies", params={"limit": 3, "offset": 3}).json()
    assert [company["id"] for company in first_page] == [1, 2, 3]
    assert [company["id"] for company in second_page] == [4, 5, 6]


def test_list_companies_rejects_invalid_limit(client: TestClient) -> None:
    assert client.get("/api/companies", params={"limit": 0}).status_code == 422


def test_financials_newest_first(client: TestClient) -> None:
    body = client.get("/api/financials/1").json()
    periods = [record["period_end"] for record in body["records"]]
    assert body["company"]["id"] == 1
    assert len(periods) == 4
    assert periods == sorted(periods, reverse=True)


def test_financials_unknown_company(client: TestClient) -> None:
    assert client.get("/api/financials/9999").status_code == 404


def test_financials_invalid_id(client: TestClient) -> None:
    assert client.get("/api/financials/abc").status_code == 422


def test_transactions_newest_first(client: TestClient) -> None:
    body = client.get("/api/accounts/7/transactions", params={"limit": 10}).json()
    times = [item["created_at"] for item in body["transactions"]]
    assert body["account_id"] == 7
    assert len(times) == 10
    assert times == sorted(times, reverse=True)


def test_transactions_unknown_account(client: TestClient) -> None:
    assert client.get("/api/accounts/9999/transactions").status_code == 404


def test_transactions_invalid_limit(client: TestClient) -> None:
    assert client.get("/api/accounts/7/transactions", params={"limit": 500}).status_code == 422


def _balance(response_body: dict[str, dict[str, str]], key: str) -> Decimal:
    return Decimal(response_body[key]["balance"])


def test_transfer_moves_money(client: TestClient) -> None:
    # Accounts 1 and 6 share a currency (currency repeats every 5 accounts).
    first = client.post(
        "/api/transfers", json={"from_account_id": 1, "to_account_id": 6, "amount": "10.00"}
    ).json()
    second = client.post(
        "/api/transfers", json={"from_account_id": 1, "to_account_id": 6, "amount": "5.50"}
    ).json()
    assert _balance(first, "source") - _balance(second, "source") == Decimal("5.50")
    assert _balance(second, "target") - _balance(first, "target") == Decimal("5.50")
    latest = client.get("/api/accounts/6/transactions", params={"limit": 1}).json()
    assert latest["transactions"][0]["kind"] == "transfer_in"


def test_transfer_currency_mismatch(client: TestClient) -> None:
    response = client.post(
        "/api/transfers", json={"from_account_id": 1, "to_account_id": 2, "amount": "1.00"}
    )
    assert response.status_code == 422


def test_transfer_insufficient_funds(client: TestClient) -> None:
    response = client.post(
        "/api/transfers", json={"from_account_id": 1, "to_account_id": 6, "amount": "999999.00"}
    )
    assert response.status_code == 409


def test_transfer_unknown_account(client: TestClient) -> None:
    response = client.post(
        "/api/transfers", json={"from_account_id": 1, "to_account_id": 9999, "amount": "1.00"}
    )
    assert response.status_code == 404


def test_transfer_invalid_input(client: TestClient) -> None:
    same_account = {"from_account_id": 1, "to_account_id": 1, "amount": "1.00"}
    negative = {"from_account_id": 1, "to_account_id": 6, "amount": "-1.00"}
    too_precise = {"from_account_id": 1, "to_account_id": 6, "amount": "1.001"}
    for body in (same_account, negative, too_precise):
        assert client.post("/api/transfers", json=body).status_code == 422


def test_create_and_read_job(client: TestClient) -> None:
    created = client.post("/api/processing-jobs", json={"job_type": "settlement", "company_id": 2})
    assert created.status_code == 201
    job = client.get(f"/api/processing-jobs/{created.json()['id']}").json()
    assert job["status"] == "queued"
    assert job["company_id"] == 2


def test_reconciliation_job_needs_no_company(client: TestClient) -> None:
    created = client.post("/api/processing-jobs", json={"job_type": "reconciliation"})
    assert created.status_code == 201


def test_job_invalid_input(client: TestClient) -> None:
    assert client.post("/api/processing-jobs", json={"job_type": "settlement"}).status_code == 422
    assert client.post("/api/processing-jobs", json={"job_type": "backup"}).status_code == 422


def test_job_unknown_company(client: TestClient) -> None:
    body = {"job_type": "settlement", "company_id": 9999}
    assert client.post("/api/processing-jobs", json=body).status_code == 404


def test_unknown_job(client: TestClient) -> None:
    assert client.get("/api/processing-jobs/9999").status_code == 404
