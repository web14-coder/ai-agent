import json
import sqlite3
from pathlib import Path

import bcrypt
import pytest
from fastapi.testclient import TestClient

from app import api, auth, database, main
from app.main import CampaignDraft, ProductDraft, app


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    path = tmp_path / "ledgerly.sqlite"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with database.database() as connection:
        cursor = connection.execute(
            "INSERT INTO users (name, email, password, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (
                "Local Owner",
                "owner@example.test",
                bcrypt.hashpw(b"secure password ", bcrypt.gensalt()).decode(),
                database.utc_now(),
                database.utc_now(),
            ),
        )
        connection.commit()
        user_id = int(cursor.lastrowid)
    return {"path": path, "user_id": user_id}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50123))


def auth_headers(workspace: dict[str, object]) -> dict[str, str]:
    with database.database() as connection:
        token = auth.create_access_token(
            connection,
            int(workspace["user_id"]),
            "test-session",
        )
    return {"Authorization": f"Bearer {token}"}


def create_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    sku: str = "TEST-PRODUCT-001",
    name: str = "TEST Demo Product",
    stock: int = 8,
    is_demo: bool = True,
) -> dict[str, object]:
    response = client.post(
        "/api/products",
        headers=headers,
        json={
            "sku": sku,
            "name": name,
            "category": "Desk accessories",
            "description": "Saved product description",
            "price": 19.99,
            "cost": 8.25,
            "stock": stock,
            "low_stock_threshold": 3,
            "is_demo": is_demo,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_login_authenticates_existing_bcrypt_hash_and_revokes_tokens(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    with database.database() as connection:
        existing_hash = connection.execute(
            "SELECT password FROM users WHERE id = ?",
            (workspace["user_id"],),
        ).fetchone()["password"]
        connection.execute(
            "UPDATE users SET password = ? WHERE id = ?",
            (existing_hash.replace("$2b$", "$2y$"), workspace["user_id"]),
        )
        connection.commit()

    login = client.post(
        "/api/login",
        json={"email": "OWNER@example.test", "password": "secure password "},
    )
    assert login.status_code == 200
    token = login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/user", headers=headers).json()["email"] == "owner@example.test"
    assert client.delete("/api/logout", headers=headers).status_code == 200
    assert client.get("/api/user", headers=headers).status_code == 401

    invalid = client.post(
        "/api/login",
        json={"email": "owner@example.test", "password": "wrong"},
    )
    assert invalid.status_code == 422
    assert "email" in invalid.json()["errors"]


def test_demo_login_is_loopback_only_and_expires(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with database.database() as connection:
        connection.execute(
            "UPDATE users SET email = ? WHERE id = ?",
            ("owner@ledgerly.test", workspace["user_id"]),
        )
        connection.commit()

    demo_login = client.post("/api/demo-login")
    assert demo_login.status_code == 200
    assert demo_login.json()["user"]["email"] == "owner@ledgerly.test"
    token_id = int(demo_login.json()["token"].split("|", 1)[0])
    with database.database() as connection:
        token = connection.execute(
            "SELECT name, expires_at FROM personal_access_tokens WHERE id = ?",
            (token_id,),
        ).fetchone()
    assert token["name"] == "local-demo-session"
    assert token["expires_at"] is not None

    monkeypatch.setattr(api, "setting", lambda name, default=None: "production" if name == "APP_ENV" else default)
    assert client.post("/api/demo-login").status_code == 404


def test_products_validate_persist_every_field_search_and_update(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    assert client.get("/api/products").status_code == 401

    product = create_product(client, headers)
    assert product == {
        "id": product["id"],
        "sku": "TEST-PRODUCT-001",
        "name": "TEST Demo Product",
        "category": "Desk accessories",
        "description": "Saved product description",
        "price": 19.99,
        "cost": 8.25,
        "stock": 8,
        "low_stock_threshold": 3,
        "stock_status": "in_stock",
        "is_demo": True,
        "created_at": product["created_at"],
    }

    filtered = client.get("/api/products?q=TEST-PRODUCT&demo=1", headers=headers)
    assert filtered.status_code == 200
    assert filtered.json()["meta"]["total"] == 1
    assert filtered.json()["data"][0]["id"] == product["id"]

    updated = client.patch(
        f"/api/products/{product['id']}",
        headers=headers,
        json={"description": "Updated description", "stock": 2},
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["description"] == "Updated description"
    assert updated.json()["data"]["stock_status"] == "low_stock"

    invalid = client.post("/api/products", headers=headers, json={"sku": "", "name": "", "price": -1})
    assert invalid.status_code == 422
    assert {"sku", "name", "price"}.issubset(invalid.json()["errors"])


def test_pos_saves_receipt_decrements_stock_and_keeps_test_sales_out_of_totals(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, stock=5, is_demo=True)
    sale = client.post(
        "/api/sales",
        headers=headers,
        json={"payment_method": "cash", "items": [{"product_id": product["id"], "quantity": 2}]},
    )
    assert sale.status_code == 201
    payload = sale.json()["data"]
    assert payload["total"] == 39.98
    assert payload["is_demo"] is True
    assert payload["items"][0]["unit_price"] == 19.99
    assert payload["items"][0]["line_total"] == 39.98
    assert client.get("/api/products", headers=headers).json()["data"][0]["stock"] == 3
    assert client.get("/api/sales/summary", headers=headers).json() == {
        "period_days": 30,
        "sales_count": 0,
        "revenue": 0.0,
        "units_sold": 0,
    }

    shortage = client.post(
        "/api/sales",
        headers=headers,
        json={"payment_method": "card", "items": [{"product_id": product["id"], "quantity": 4}]},
    )
    assert shortage.status_code == 422
    assert "Insufficient stock" in shortage.json()["errors"]["items"][0]
    with database.database() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1


def test_non_demo_pos_sales_are_counted_in_real_sales_summary(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, sku="REAL-001", name="Real product", is_demo=False)
    client.post(
        "/api/sales",
        headers=headers,
        json={"payment_method": "card", "items": [{"product_id": product["id"], "quantity": 1}]},
    ).raise_for_status()

    summary = client.get("/api/sales/summary", headers=headers)
    assert summary.json()["sales_count"] == 1
    assert summary.json()["revenue"] == 19.99
    assert summary.json()["units_sold"] == 1


def test_product_analysis_runs_against_saved_products_and_audits(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, stock=2)
    seen: list[object] = []
    monkeypatch.setattr(
        main,
        "generate_inventory_analysis",
        lambda products: seen.extend(products) or "TEST stock is below the saved threshold.",
    )

    response = client.post(
        "/api/agents/product-analysis",
        headers=headers,
        json={"product_ids": [product["id"]]},
    )
    assert response.status_code == 200
    assert response.json()["product_count"] == 1
    assert response.json()["analysis"].startswith("TEST")
    assert seen[0].name == "TEST Demo Product"
    with database.database() as connection:
        run = connection.execute("SELECT status, output FROM agent_runs").fetchone()
    assert tuple(run) == ("succeeded", "TEST stock is below the saved threshold.")


def test_product_creation_draft_saves_every_ai_field_and_audits_success(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    create_product(client, headers)
    monkeypatch.setattr(
        main,
        "generate_demo_product",
        lambda _names: ProductDraft(
            name="Woven Desk Organizer",
            category="Storage",
            description="A fictional organizer.",
            price=25.50,
            cost=8.25,
            stock=12,
            low_stock_threshold=4,
        ),
    )
    monkeypatch.setattr(
        main,
        "review_demo_product",
        lambda _draft: main.ProductReview(
            approved=True,
            feedback="Approved: the fields are complete and internally consistent.",
        ),
    )

    draft_response = client.post(
        "/api/agents/product-create",
        headers=headers,
        json={"automatic": False},
    )
    assert draft_response.status_code == 200
    draft = draft_response.json()["product_draft"]
    assert draft == {
        "name": "TEST - Woven Desk Organizer",
        "category": "Storage",
        "description": "A fictional organizer.",
        "price": 25.5,
        "cost": 8.25,
        "stock": 12,
        "low_stock_threshold": 4,
        "sku": draft["sku"],
        "is_demo": True,
    }

    unreviewed = client.post(
        f"/api/agents/product-create/{draft_response.json()['run_id']}/save",
        headers=headers,
    )
    assert unreviewed.status_code == 409

    review = client.post(
        f"/api/agents/product-create/{draft_response.json()['run_id']}/review",
        headers=headers,
    )
    assert review.status_code == 200
    assert review.json()["approved"] is True
    assert review.json()["agent"] == "product_reviewer"

    saved = client.post(
        f"/api/agents/product-create/{draft_response.json()['run_id']}/save",
        headers=headers,
    )
    assert saved.status_code == 201
    assert saved.json()["product"]["name"] == draft["name"]
    assert saved.json()["product"]["category"] == "Storage"
    assert saved.json()["product"]["description"] == "A fictional organizer."
    assert saved.json()["product"]["price"] == 25.5
    assert saved.json()["product"]["cost"] == 8.25
    assert saved.json()["product"]["stock"] == 12
    assert saved.json()["product"]["low_stock_threshold"] == 4
    with database.database() as connection:
        run = connection.execute(
            "SELECT status, input, output FROM agent_runs WHERE agent = 'product_manager' ORDER BY id DESC"
        ).fetchone()
        reviewer = connection.execute(
            "SELECT status, output FROM agent_runs WHERE agent = 'product_reviewer' ORDER BY id DESC"
        ).fetchone()
        product = connection.execute("SELECT * FROM products WHERE sku = ?", (draft["sku"],)).fetchone()
    assert run["status"] == "succeeded"
    assert json.loads(run["input"])["draft"]["description"] == "A fictional organizer."
    assert json.loads(run["input"])["review"]["approved"] is True
    assert reviewer["status"] == "succeeded"
    assert json.loads(reviewer["output"])["approved"] is True
    assert product["stock"] == 12

    repeated = client.post(
        f"/api/agents/product-create/{draft_response.json()['run_id']}/save",
        headers=headers,
    )
    assert repeated.status_code == 409


def test_product_creation_uses_audited_local_draft_after_gemini_quota(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    create_product(
        client,
        headers,
        sku="TEST-EXISTING-001",
        name="TEST - Modular Cable Organizer",
    )

    def raise_quota_error(_names: list[main.ExistingProductName]) -> main.ProductDraft:
        raise main.HTTPException(status_code=429, detail="Gemini quota reached.")

    monkeypatch.setattr(main, "generate_demo_product", raise_quota_error)

    response = client.post("/api/agents/product-create", headers=headers, json={})
    assert response.status_code == 200
    payload = response.json()
    assert payload["generation_source"] == "local_quota_fallback"
    assert "Gemini quota was reached" in payload["message"]
    assert payload["product_draft"]["name"] != "TEST - Modular Cable Organizer"

    with database.database() as connection:
        run = connection.execute(
            "SELECT status, input, output FROM agent_runs WHERE id = ?",
            (payload["run_id"],),
        ).fetchone()
    assert run["status"] == "drafted"
    assert json.loads(run["input"])["generation_source"] == "local_quota_fallback"
    assert json.loads(run["output"])["generation_source"] == "local_quota_fallback"

    review = client.post(
        f"/api/agents/product-create/{payload['run_id']}/review",
        headers=headers,
    )
    assert review.status_code == 200
    assert review.json()["approved"] is True

    saved = client.post(
        f"/api/agents/product-create/{payload['run_id']}/save",
        headers=headers,
    )
    assert saved.status_code == 201
    assert saved.json()["product"]["name"] == payload["product_draft"]["name"]
    assert "local generator because Gemini quota was reached" in saved.json()["message"]
    with database.database() as connection:
        saved_run = connection.execute(
            "SELECT status, output FROM agent_runs WHERE id = ?",
            (payload["run_id"],),
        ).fetchone()
    assert saved_run["status"] == "succeeded"
    assert json.loads(saved_run["output"])["generation_source"] == "local_quota_fallback"


def test_automatic_product_creation_skips_gemini_and_uses_local_generator(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)

    def unexpected_gemini_call(_names: list[main.ExistingProductName]) -> main.ProductDraft:
        raise AssertionError("Automatic product creation must not wait for Gemini.")

    monkeypatch.setattr(main, "generate_demo_product", unexpected_gemini_call)

    response = client.post(
        "/api/agents/product-create",
        headers=headers,
        json={"automatic": True},
    )
    assert response.status_code == 200
    draft = response.json()
    assert draft["generation_source"] == "local_automatic"
    assert "without a Gemini wait" in draft["message"]
    assert draft["product_draft"]["sku"].startswith("TEST-AI-AUTO-")

    review = client.post(
        f"/api/agents/product-create/{draft['run_id']}/review",
        headers=headers,
    )
    assert review.status_code == 200
    assert review.json()["approved"] is True
    saved = client.post(
        f"/api/agents/product-create/{draft['run_id']}/save",
        headers=headers,
    )
    assert saved.status_code == 201
    assert "Gemini was skipped to keep it fast" in saved.json()["message"]
    with database.database() as connection:
        run = connection.execute(
            "SELECT status, input, output FROM agent_runs WHERE id = ?",
            (draft["run_id"],),
        ).fetchone()
    assert run["status"] == "succeeded"
    assert json.loads(run["input"])["generation_source"] == "local_automatic"
    assert json.loads(run["output"])["generation_source"] == "local_automatic"


def test_full_test_cycle_creates_demo_product_sale_task_and_report(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)

    def unexpected_gemini_call(_names: list[main.ExistingProductName]) -> main.ProductDraft:
        raise AssertionError("The local TEST cycle must not wait for Gemini.")

    monkeypatch.setattr(main, "generate_demo_product", unexpected_gemini_call)

    draft_response = client.post(
        "/api/agents/product-create",
        headers=headers,
        json={"test_cycle": True},
    )
    assert draft_response.status_code == 200
    draft = draft_response.json()
    assert draft["generation_source"] == "local_test_cycle"
    assert draft["product_draft"]["sku"].startswith("TEST-AI-CYCLE-")
    assert draft["product_draft"]["stock"] > 0

    review = client.post(
        f"/api/agents/product-create/{draft['run_id']}/review",
        headers=headers,
    )
    assert review.status_code == 200
    assert review.json()["approved"] is True
    saved = client.post(
        f"/api/agents/product-create/{draft['run_id']}/save",
        headers=headers,
    )
    assert saved.status_code == 201
    product = saved.json()["product"]

    sale = client.post(
        "/api/sales",
        headers=headers,
        json={"payment_method": "cash", "items": [{"product_id": product["id"], "quantity": 1}]},
    )
    assert sale.status_code == 201
    assert sale.json()["data"]["is_demo"] is True
    assert sale.json()["data"]["items"][0]["sku"] == product["sku"]

    task_result = client.post(
        "/api/agents/tasks/generate",
        headers=headers,
        json={"test_sale_id": sale.json()["data"]["id"]},
    )
    assert task_result.status_code == 200
    assert any("Review TEST sale" in task["title"] for task in task_result.json()["data"])

    report_response = client.post(
        "/api/agents/reports",
        headers=headers,
        json={"report_type": "sales"},
    )
    assert report_response.status_code == 200
    metrics = report_response.json()["data"]["content"]["metrics"]
    assert metrics["test_sales_last_30_days"] == 1
    assert metrics["real_sales_last_30_days"] == 0
    assert client.get("/api/sales/summary", headers=headers).json()["revenue"] == 0


def test_product_reviewer_rejection_prevents_ai_draft_saving(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    monkeypatch.setattr(
        main,
        "generate_demo_product",
        lambda _names: ProductDraft(
            name="Unclear Desk Tool",
            category="Storage",
            description="A fictional desk item.",
            price=25,
            cost=8,
            stock=12,
            low_stock_threshold=4,
        ),
    )
    monkeypatch.setattr(
        main,
        "review_demo_product",
        lambda _draft: main.ProductReview(
            approved=False,
            feedback="Rejected: the product claims need clarification.",
        ),
    )

    draft = client.post("/api/agents/product-create", headers=headers, json={}).json()
    review = client.post(
        f"/api/agents/product-create/{draft['run_id']}/review",
        headers=headers,
    )
    assert review.status_code == 200
    assert review.json()["approved"] is False
    assert "Rejected" in review.json()["feedback"]

    save = client.post(
        f"/api/agents/product-create/{draft['run_id']}/save",
        headers=headers,
    )
    assert save.status_code == 409
    with database.database() as connection:
        manager = connection.execute(
            "SELECT status FROM agent_runs WHERE id = ?",
            (draft["run_id"],),
        ).fetchone()
        reviewer = connection.execute(
            "SELECT status FROM agent_runs WHERE agent = 'product_reviewer'"
        ).fetchone()
        saved_product = connection.execute(
            "SELECT 1 FROM products WHERE sku = ?",
            (draft["product_draft"]["sku"],),
        ).fetchone()
    assert manager["status"] == "rejected"
    assert reviewer["status"] == "succeeded"
    assert saved_product is None


def test_local_customer_inbox_reply_and_approval_workflow(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    customer_response = client.post(
        "/api/customers",
        headers=headers,
        json={"name": "Avery Customer", "email": "AVERY@example.test", "phone": "555-0101"},
    )
    assert customer_response.status_code == 201
    customer = customer_response.json()["data"]
    assert customer["email"] == "avery@example.test"
    assert client.get("/api/customers", headers=headers).json()["data"][0]["id"] == customer["id"]

    message_response = client.post(
        "/api/inbox",
        headers=headers,
        json={
            "customer_id": customer["id"],
            "sender": customer["name"],
            "subject": "Delivery question",
            "message": "Could you confirm the status of my order?",
        },
    )
    assert message_response.status_code == 201
    message = message_response.json()["data"]
    assert message["status"] == "open"

    draft = client.post(
        f"/api/inbox/{message['id']}/draft-reply",
        headers=headers,
    )
    assert draft.status_code == 200
    assert "Nothing was sent" in draft.json()["message"]
    assert draft.json()["data"]["status"] == "drafted"
    assert draft.json()["data"]["reply_draft"]

    pending = client.get("/api/approvals", headers=headers).json()["data"]
    assert len(pending) == 1
    assert pending[0]["kind"] == "inbox_reply"
    decision = client.post(
        f"/api/approvals/{pending[0]['id']}/decision",
        headers=headers,
        json={"decision": "approved"},
    )
    assert decision.status_code == 200
    assert "has not been sent" in decision.json()["message"]
    assert decision.json()["data"]["status"] == "approved"
    assert client.post(
        f"/api/approvals/{pending[0]['id']}/decision",
        headers=headers,
        json={"decision": "rejected"},
    ).status_code == 409


def test_form_security_check_uses_disposable_database_only(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, stock=6)
    customer = client.post(
        "/api/customers",
        headers=headers,
        json={"name": "Existing Customer", "email": "existing@example.test"},
    ).json()["data"]
    client.post(
        "/api/inbox",
        headers=headers,
        json={
            "customer_id": customer["id"],
            "sender": customer["name"],
            "subject": "Existing subject",
            "message": "Existing message",
        },
    ).raise_for_status()

    before_counts: dict[str, int] = {}
    with database.database() as connection:
        for table in ("products", "sales", "sale_items", "customers", "inbox_messages"):
            before_counts[table] = int(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )

    response = client.post("/api/agents/form-security-check", headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "succeeded"
    assert result["agent"] == "form_security_tester"
    assert len(result["checks"]) == 6
    assert all(check["passed"] for check in result["checks"])

    with database.database() as connection:
        for table, expected_count in before_counts.items():
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == expected_count
        assert connection.execute(
            "SELECT stock FROM products WHERE id = ?",
            (product["id"],),
        ).fetchone()["stock"] == 6
        run = connection.execute(
            "SELECT status, output FROM agent_runs WHERE id = ?",
            (result["run_id"],),
        ).fetchone()
    assert run["status"] == "succeeded"
    assert "isolated form SQL-safety checks passed" in run["output"]


def test_form_security_check_is_disabled_outside_local_sqlite(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "local_sqlite_workspace", lambda: False)
    response = client.post(
        "/api/agents/form-security-check",
        headers=auth_headers(workspace),
    )
    assert response.status_code == 403
    assert "local SQLite workspace" in response.json()["message"]


def test_cms_qa_agent_checks_core_modules_without_changing_live_data(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    business_tables = (
        "products",
        "sales",
        "sale_items",
        "customers",
        "inbox_messages",
        "agent_tasks",
        "agent_approvals",
    )
    with database.database() as connection:
        before_counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in business_tables
        }

    response = client.post("/api/agents/cms-qa", headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["agent"] == "cms_qa_agent"
    assert result["status"] == "succeeded"
    assert result["checks"]
    assert all(check["status"] != "failed" for check in result["checks"])
    assert any(check["status"] == "skipped" for check in result["checks"])
    assert {
        "Products",
        "Sales & POS",
        "Customers",
        "Inbox & Approvals",
        "Tasks",
        "Reports",
        "Forms & Security",
        "Isolation",
    }.issubset({check["module"] for check in result["checks"]})

    with database.database() as connection:
        for table, expected_count in before_counts.items():
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == expected_count
        run = connection.execute(
            "SELECT status, output FROM agent_runs WHERE id = ?",
            (result["run_id"],),
        ).fetchone()
        report = connection.execute(
            "SELECT report_type, content FROM agent_reports WHERE id = ?",
            (result["report_id"],),
        ).fetchone()
    assert run["status"] == "succeeded"
    assert json.loads(run["output"])["report_id"] == result["report_id"]
    assert report["report_type"] == "qa"
    assert json.loads(report["content"])["metrics"]["failed_checks"] == 0

    saved_reports = client.get("/api/reports", headers=headers).json()["data"]
    assert any(row["id"] == result["report_id"] and row["report_type"] == "qa" for row in saved_reports)


def test_cms_qa_agent_is_disabled_outside_local_sqlite(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "local_sqlite_workspace", lambda: False)
    response = client.post("/api/agents/cms-qa", headers=auth_headers(workspace))
    assert response.status_code == 403
    assert "local SQLite workspace" in response.json()["message"]


def test_agent_generates_idempotent_tasks_and_saved_data_reports(
    workspace: dict[str, object],
    client: TestClient,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, stock=2)
    message = client.post(
        "/api/inbox",
        headers=headers,
        json={"sender": "Local customer", "subject": "Need help", "message": "Please contact me."},
    )
    assert message.status_code == 201

    generated = client.post("/api/agents/tasks/generate", headers=headers)
    assert generated.status_code == 200
    assert generated.json()["created_count"] == 2
    tasks = client.get("/api/tasks", headers=headers).json()["data"]
    assert len(tasks) == 2
    assert any(f"Review stock: {product['name']}" in task["title"] for task in tasks)
    assert client.get("/api/products", headers=headers).json()["data"][0]["stock"] == 2

    repeated = client.post("/api/agents/tasks/generate", headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["created_count"] == 0
    assert len(client.get("/api/tasks", headers=headers).json()["data"]) == 2

    updated = client.patch(
        f"/api/tasks/{tasks[0]['id']}",
        headers=headers,
        json={"status": "done"},
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["status"] == "done"

    report_response = client.post(
        "/api/agents/reports",
        headers=headers,
        json={"report_type": "inventory"},
    )
    assert report_response.status_code == 200
    report = report_response.json()["data"]
    assert report["content"]["metrics"]["products"] == 1
    assert report["content"]["metrics"]["low_stock_products"] == 1
    assert "saved local SQLite records only" in report["content"]["data_note"]
    assert client.get("/api/reports", headers=headers).json()["data"][0]["id"] == report["id"]


def test_product_agent_failures_are_audited(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    monkeypatch.setattr(
        main,
        "generate_demo_product",
        lambda _names: (_ for _ in ()).throw(HTTPErrorForTest()),
    )
    response = client.post("/api/agents/product-create", headers=headers, json={})
    assert response.status_code == 502
    assert "agent encountered an unexpected error" in response.json()["message"].lower()
    with database.database() as connection:
        run = connection.execute("SELECT status, error_message FROM agent_runs").fetchone()
    assert run["status"] == "failed"
    assert run["error_message"]


class HTTPErrorForTest(RuntimeError):
    pass


def test_sales_and_marketing_agents_use_persisted_records(
    workspace: dict[str, object],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = auth_headers(workspace)
    product = create_product(client, headers, stock=5)
    sale = client.post(
        "/api/sales",
        headers=headers,
        json={"payment_method": "cash", "items": [{"product_id": product["id"], "quantity": 1}]},
    )
    assert sale.status_code == 201

    seen_sales: list[object] = []
    monkeypatch.setattr(
        main,
        "analyze_sales",
        lambda sales: seen_sales.extend(sales) or "One TEST sale was analyzed separately.",
    )
    sales_response = client.post("/api/agents/sales-analysis", headers=headers)
    assert sales_response.status_code == 200
    assert sales_response.json()["sales_count"] == 1
    assert seen_sales[0].items[0].sku == product["sku"]

    seen_marketing: list[object] = []
    monkeypatch.setattr(
        main,
        "draft_marketing_campaign",
        lambda request: seen_marketing.append(request) or CampaignDraft(
            campaign_name="TEST Workspace Refresh",
            product_sku=product["sku"],
            audience="Workspace organizers",
            caption="A fictional demo campaign.",
            call_to_action="See the product",
            data_note="TEST data only.",
        ),
    )
    marketing_response = client.post("/api/agents/marketing-draft", headers=headers)
    assert marketing_response.status_code == 200
    assert marketing_response.json()["published"] is False
    assert marketing_response.json()["campaign"]["product_sku"] == product["sku"]
    assert seen_marketing[0].products[0].sku == product["sku"]
    assert seen_marketing[0].top_sellers[0].is_demo is True
    approvals = client.get("/api/approvals", headers=headers).json()["data"]
    assert approvals[0]["kind"] == "marketing_campaign"
    assert approvals[0]["status"] == "pending"
    approved_campaign = client.post(
        f"/api/approvals/{approvals[0]['id']}/decision",
        headers=headers,
        json={"decision": "approved"},
    )
    assert approved_campaign.status_code == 200
    assert "not been sent or published" in approved_campaign.json()["message"]
    with database.database() as connection:
        runs = connection.execute("SELECT agent, status FROM agent_runs ORDER BY id").fetchall()
    assert [tuple(run) for run in runs] == [
        ("sales_manager", "succeeded"),
        ("marketing_manager", "succeeded"),
    ]
