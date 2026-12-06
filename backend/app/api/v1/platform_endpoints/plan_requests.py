"""Requests for a paid plan, sent from the front page while sales are paused.

Temporary, like ``BILLING_SALES_PAUSED``: while nothing is sold, a visitor who
wants a paid plan asks for one. The request is mailed to the deployment's
operations contact address.
"""

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import EmailStr, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import SessionDep
from app.core import audit_context
from app.core.config import settings
from app.core.messages import PlanRequestMessages
from app.core.rate_limit import limiter
from app.schemas.base import SanitizedBaseModel
from app.services import captcha as captcha_service
from app.services import email as email_service
from app.services.platform import app_settings as app_settings_service

router = APIRouter()


class PlanRequestCreate(SanitizedBaseModel):
    """Who is asking, and what they want."""

    email: EmailStr
    message: str = Field(min_length=1, max_length=2000)
    captcha_token: str | None = None


async def plan_request_recipient(session: AsyncSession) -> str | None:
    """The operations address a request goes to, or None where nothing takes
    one: sales are not paused, or there is no address or mail server. ``/config``
    asks the same, so the front page offers the form only where it can send."""
    if not (settings.BILLING_URL and settings.BILLING_SALES_PAUSED):
        return None
    address = (
        await app_settings_service.get_app_settings(session)
    ).intake_general_contact
    if not address or not await email_service.email_configured(session):
        return None
    return address


@router.post("/plan-requests", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/hour")
async def request_paid_plan(
    request: Request, payload: PlanRequestCreate, session: SessionDep
) -> None:
    """Mail a visitor's request for a paid plan to the operations address,
    with the visitor as the address to reply to."""
    recipient = await plan_request_recipient(session)
    if recipient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=PlanRequestMessages.NOT_TAKEN
        )
    await captcha_service.verify_or_raise(
        payload.captcha_token, remote_ip=audit_context.client_ip()
    )
    try:
        await email_service.send_plan_request_email(
            session,
            recipient=recipient,
            requester=str(payload.email),
            message=payload.message,
        )
    except RuntimeError:
        # ``send_email`` has logged why.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=PlanRequestMessages.NOT_SENT,
        ) from None
