"""The front page's requests for a paid plan, taken only while sales are paused."""

from unittest.mock import AsyncMock

from httpx2 import AsyncClient

from app.core.config import settings
from app.models.platform.app_setting import AppSetting
from app.services import email as email_service


async def test_a_plan_request_reaches_the_operations_address_only_while_sales_are_paused(
    client: AsyncClient, session, monkeypatch
):
    """Selling as usual, nothing takes a request and ``/config`` offers no form.
    Paused, with an operations address and mail to send with, ``/config``
    offers it and the request is mailed to that address."""
    sent = AsyncMock()
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))
    monkeypatch.setattr(email_service, "send_plan_request_email", sent)
    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.com")
    row = await session.get(AppSetting, 1) or AppSetting(id=1)
    row.intake_general_contact = "ops@example.com"
    session.add(row)
    await session.commit()
    body = {"email": "visitor@example.com", "message": "Gold for our club, please."}

    monkeypatch.setattr(settings, "BILLING_SALES_PAUSED", False)
    billing = (await client.get("/api/v1/config")).json()["billing"]
    assert billing["sales_paused"] is False
    assert billing["takes_plan_requests"] is False
    response = await client.post("/api/v1/plan-requests", json=body)
    assert response.status_code == 404
    assert response.json()["detail"] == "PLAN_REQUESTS_NOT_TAKEN"

    monkeypatch.setattr(settings, "BILLING_SALES_PAUSED", True)
    billing = (await client.get("/api/v1/config")).json()["billing"]
    assert billing["sales_paused"] is True
    assert billing["takes_plan_requests"] is True
    response = await client.post("/api/v1/plan-requests", json=body)
    assert response.status_code == 204
    sent.assert_awaited_once()
    assert sent.await_args is not None
    assert sent.await_args.kwargs == {
        "recipient": "ops@example.com",
        "requester": "visitor@example.com",
        "message": "Gold for our club, please.",
    }
