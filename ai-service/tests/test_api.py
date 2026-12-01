from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.genai.errors import ClientError, ServerError

from app import main
from app.main import (
    CampaignDraft,
    ExistingProductName,
    ProductDraft,
    app,
)

client = TestClient(app)


def sample_product() -> dict[str, object]:
    return {
        "sku": "TEST-GEMINI-001",
        "name": "TEST - Gemini Inventory Sample",
        "category": "Demo accessories",
        "stock": 3,
        "low_stock_threshold": 5,
        "price": "29.99",
        "is_demo": True,
    }


def test_health_endpoint_reports_service_status() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_analysis_reports_a_missing_gemini_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.main.setting", lambda _name, default=None: default)

    response = client.post("/analyze", json={"products": [sample_product()]})

    assert response.status_code == 503
    assert response.json()["message"].startswith("GEMINI_API_KEY is not configured")


def test_analysis_rejects_empty_or_invalid_inventory() -> None:
    empty = client.post("/analyze", json={"products": []})
    negative_stock = sample_product() | {"stock": -1}
    invalid = client.post("/analyze", json={"products": [negative_stock]})

    assert empty.status_code == 422
    assert invalid.status_code == 422


def test_generate_product_returns_a_synthetic_product_draft(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.generate_demo_product",
        lambda existing_products: ProductDraft(
            name="Woven Desk Organizer",
            category="Desk accessories",
            description="A fictional woven organizer for pens and small supplies.",
            price=24.99,
            cost=8.50,
            stock=12,
            low_stock_threshold=4,
        ),
    )

    response = client.post(
        "/generate-product",
        json={"existing_products": [{"name": "TEST - Current sample"}]},
    )

    assert response.status_code == 200
    assert response.json()["product"]["name"] == "Woven Desk Organizer"
    assert response.json()["product"]["cost"] <= response.json()["product"]["price"]


def test_generate_product_reports_a_missing_gemini_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.main.setting", lambda _name, default=None: default)

    response = client.post("/generate-product", json={"existing_products": []})

    assert response.status_code == 503
    assert response.json()["message"].startswith("GEMINI_API_KEY is not configured")


def test_invalid_gemini_key_returns_safe_configuration_error() -> None:
    class StubCrew:
        def kickoff(self):
            raise ClientError(400, {
                "error": {
                    "code": 400,
                    "message": "API key not valid.",
                    "status": "INVALID_ARGUMENT",
                    "details": [{
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "API_KEY_INVALID",
                    }],
                },
            })

    with pytest.raises(HTTPException) as exception:
        main.kickoff_with_gemini_error_handling(StubCrew())

    assert exception.value.status_code == 503
    assert "fresh Gemini API key" in exception.value.detail
    assert "API_KEY_INVALID" not in exception.value.detail


def test_gemini_client_uses_a_bounded_timeout_without_retries(monkeypatch) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        main,
        "setting",
        lambda name, default=None: "test-key" if name == "GEMINI_API_KEY" else default,
    )
    monkeypatch.setattr(main, "LLM", lambda **kwargs: captured.update(kwargs) or object())

    main.create_gemini_llm(0.1)

    client_params = captured["client_params"]
    assert isinstance(client_params, dict)
    http_options = client_params["http_options"]
    assert http_options.timeout == main.GEMINI_REQUEST_TIMEOUT_MS
    assert http_options.retry_options.attempts == 1


def test_gemini_timeout_returns_a_clear_gateway_timeout() -> None:
    class StubCrew:
        def kickoff(self):
            raise httpx.ReadTimeout("request details are not exposed")

    with pytest.raises(HTTPException) as exception:
        main.kickoff_with_gemini_error_handling(StubCrew())

    assert exception.value.status_code == 504
    assert "35 seconds" in exception.value.detail


def test_gemini_server_errors_return_a_retryable_service_error() -> None:
    class StubCrew:
        def kickoff(self):
            raise ServerError(503, {"error": {"status": "UNAVAILABLE"}})

    with pytest.raises(HTTPException) as exception:
        main.kickoff_with_gemini_error_handling(StubCrew())

    assert exception.value.status_code == 503
    assert "temporarily unavailable" in exception.value.detail


def test_unavailable_gemini_model_returns_configuration_error() -> None:
    class StubCrew:
        def kickoff(self):
            raise ClientError(404, {
                "error": {
                    "code": 404,
                    "message": "Model is no longer available.",
                    "status": "NOT_FOUND",
                },
            })

    with pytest.raises(HTTPException) as exception:
        main.kickoff_with_gemini_error_handling(StubCrew())

    assert exception.value.status_code == 503
    assert "GEMINI_MODEL" in exception.value.detail


def test_generate_product_rejects_more_than_one_hundred_existing_names() -> None:
    response = client.post(
        "/generate-product",
        json={"existing_products": [{"name": f"TEST {index}"} for index in range(101)]},
    )

    assert response.status_code == 422


def test_product_generation_uses_structured_crewai_output_without_network(monkeypatch) -> None:
    expected = ProductDraft(
        name="Woven Desk Organizer",
        category="Desk accessories",
        description="A fictional organizer for small desk supplies.",
        price=24.99,
        cost=8.50,
        stock=12,
        low_stock_threshold=4,
    )
    monkeypatch.setattr(
        main,
        "setting",
        lambda name, default=None: "test-key" if name == "GEMINI_API_KEY" else default,
    )
    monkeypatch.setattr(main, "LLM", lambda **_kwargs: object())
    monkeypatch.setattr(main, "Agent", lambda **_kwargs: object())
    monkeypatch.setattr(main, "Task", lambda **kwargs: kwargs)

    class StubCrew:
        def __init__(self, **_kwargs) -> None:
            pass

        def kickoff(self):
            return SimpleNamespace(pydantic=expected)

    monkeypatch.setattr(main, "Crew", StubCrew)

    result = main.generate_demo_product([ExistingProductName(name="TEST - Current sample")])

    assert result == expected


def test_sales_agent_endpoint_analyzes_supplied_records(monkeypatch) -> None:
    monkeypatch.setattr("app.main.analyze_sales", lambda sales: "One saved sale; no trend can be established.")

    response = client.post(
        "/analyze-sales",
        json={
            "sales": [{
                "receipt_number": "SALE-001",
                "sold_at": "2026-11-29T01:00:00Z",
                "total": 25,
                "is_demo": False,
                "items": [{
                    "name": "Woven organizer",
                    "sku": "REAL-001",
                    "quantity": 2,
                    "unit_price": 12.5,
                    "unit_cost": 4.25,
                    "line_total": 25,
                }],
            }],
        },
    )

    assert response.status_code == 200
    assert response.json()["sales_count"] == 1
    assert "no trend" in response.json()["analysis"]


def test_sales_agent_rejects_empty_sales_data() -> None:
    response = client.post("/analyze-sales", json={"sales": []})

    assert response.status_code == 422


def test_marketing_agent_endpoint_returns_an_unpublished_draft(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.draft_marketing_campaign",
        lambda request: CampaignDraft(
            campaign_name="TEST Desk Refresh",
            product_sku="TEST-001",
            audience="People organizing a home workspace",
            caption="TEST: Bring a little order to your desk.",
            call_to_action="See the organizer",
            data_note="No verified sales history was available.",
        ),
    )

    response = client.post(
        "/draft-campaign",
        json={
            "products": [{
                "sku": "TEST-001",
                "name": "TEST Woven organizer",
                "category": "Desk accessories",
                "price": 19.99,
                "stock": 6,
                "is_demo": True,
            }],
            "top_sellers": [],
        },
    )

    assert response.status_code == 200
    assert response.json()["campaign"]["product_sku"] == "TEST-001"
    assert "no verified sales" in response.json()["campaign"]["data_note"].lower()


def test_marketing_agent_rejects_empty_product_catalog() -> None:
    response = client.post("/draft-campaign", json={"products": [], "top_sellers": []})

    assert response.status_code == 422
