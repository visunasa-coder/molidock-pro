from collections.abc import Mapping

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_user
from app.models import Plan, StripeWebhookEvent, User


router = APIRouter(prefix="/billing", tags=["billing"])
MAX_STRIPE_WEBHOOK_BYTES = 1024 * 1024


@router.post("/checkout/{plan}")
def create_checkout(plan: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    settings = get_settings()
    price_by_plan = {"pro": settings.stripe_pro_price_id, "lab": settings.stripe_lab_price_id}
    if plan not in price_by_plan:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Supported plans: pro, lab")
    if user.plan in {Plan.pro, Plan.lab}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Manage an existing subscription through the billing portal.",
        )
    if not settings.stripe_secret_key or not price_by_plan[plan]:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe is not configured")

    try:
        import stripe
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe package is not installed") from exc

    stripe.api_key = settings.stripe_secret_key
    try:
        session = stripe.checkout.Session.create(
            mode="subscription",
            customer=user.stripe_customer_id or None,
            customer_email=None if user.stripe_customer_id else user.email,
            line_items=[{"price": price_by_plan[plan], "quantity": 1}],
            success_url=f"{settings.frontend_base_url}/?billing=success",
            cancel_url=f"{settings.frontend_base_url}/?billing=cancel",
            metadata={"user_id": str(user.id), "plan": plan},
            subscription_data={"metadata": {"user_id": str(user.id), "plan": plan}},
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Stripe could not create a checkout session.",
        ) from exc
    return {"checkout_url": session.url}


@router.post("/portal")
def create_billing_portal(user: User = Depends(get_current_user)) -> dict:
    settings = get_settings()
    if not settings.stripe_secret_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe is not configured")
    if not user.stripe_customer_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No billing customer is linked to this account")
    try:
        import stripe
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe package is not installed") from exc

    stripe.api_key = settings.stripe_secret_key
    try:
        session = stripe.billing_portal.Session.create(
            customer=user.stripe_customer_id,
            return_url=settings.frontend_base_url,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Stripe could not create a billing management session.",
        ) from exc
    return {"portal_url": session.url}


@router.post("/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    if not settings.stripe_secret_key or not settings.stripe_webhook_secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe webhook is not configured")

    try:
        import stripe
    except ImportError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe package is not installed") from exc

    payload = await _read_webhook_payload(request)
    signature = request.headers.get("stripe-signature", "")
    try:
        event = stripe.Webhook.construct_event(payload, signature, settings.stripe_webhook_secret)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe webhook") from exc

    event_type = event.get("type") if isinstance(event, Mapping) else None
    event_id = event.get("id") if isinstance(event, Mapping) else None
    event_data = event.get("data") if isinstance(event, Mapping) else None
    event_object = event_data.get("object") if isinstance(event_data, Mapping) else None
    if (
        not isinstance(event_id, str)
        or not 1 <= len(event_id) <= 255
        or not isinstance(event_type, str)
        or not 1 <= len(event_type) <= 255
        or not isinstance(event_object, Mapping)
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed Stripe webhook event")

    event_created = event.get("created")
    if event_created is not None and (
        isinstance(event_created, bool) or not isinstance(event_created, int) or event_created < 0
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed Stripe webhook event")

    db.add(
        StripeWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            event_created=event_created,
        )
    )
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if db.get(StripeWebhookEvent, event_id) is not None:
            return {"received": True, "duplicate": True}
        raise HTTPException(status_code=500, detail="Stripe event could not be recorded") from None

    try:
        apply_stripe_event(
            db,
            settings,
            event_type,
            event_object,
            event_created=event_created,
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {"received": True, "duplicate": False}


async def _read_webhook_payload(request: Request) -> bytes:
    """Read a webhook body with a hard cap before buffering it for signature verification."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            announced_length = int(content_length)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid webhook content length") from None
        if announced_length < 0:
            raise HTTPException(status_code=400, detail="Invalid webhook content length")
        if announced_length > MAX_STRIPE_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Stripe webhook payload is too large")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_STRIPE_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Stripe webhook payload is too large")
        chunks.append(chunk)
    return b"".join(chunks)


def apply_stripe_event(
    db: Session,
    settings,
    event_type: str,
    data: dict,
    *,
    event_created: int | None = None,
    commit: bool = True,
) -> None:
    """Apply signed Stripe subscription state to account entitlements."""
    if event_type not in {
        "checkout.session.completed",
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "customer.subscription.paused",
        "customer.subscription.resumed",
    }:
        return

    metadata = data.get("metadata") or {}
    user = _user_from_billing_event(db, metadata, data.get("customer"))
    if user is None:
        return

    subscription_id = data.get("subscription") if event_type == "checkout.session.completed" else data.get("id")
    if not isinstance(subscription_id, str) or not subscription_id:
        return
    if user.stripe_subscription_id and user.stripe_subscription_id != subscription_id:
        return
    last_event_created = user.stripe_subscription_event_created
    if (
        event_created is not None
        and last_event_created is not None
        and event_created < last_event_created
    ):
        return
    if (
        not user.stripe_subscription_id
        and event_created is not None
        and last_event_created is not None
        and event_created <= last_event_created
    ):
        return

    configured_prices = {
        settings.stripe_pro_price_id: Plan.pro,
        settings.stripe_lab_price_id: Plan.lab,
    }
    configured_prices.pop("", None)

    next_plan = Plan.free
    if event_type == "checkout.session.completed":
        requested_plan = metadata.get("plan")
        payment_status = data.get("payment_status")
        subscription_id = data.get("subscription")
        if (
            data.get("mode") == "subscription"
            and payment_status in {"paid", "no_payment_required"}
            and subscription_id
            and requested_plan in {Plan.pro.value, Plan.lab.value}
            and (
                settings.stripe_pro_price_id
                if requested_plan == Plan.pro.value
                else settings.stripe_lab_price_id
            )
        ):
            next_plan = Plan(requested_plan)
        else:
            return
    elif event_type in {"customer.subscription.created", "customer.subscription.updated", "customer.subscription.resumed"}:
        if data.get("status") in {"active", "trialing"}:
            price_id = _subscription_price_id(data)
            next_plan = configured_prices.get(price_id, Plan.free)

    user.plan = next_plan
    user.stripe_customer_id = data.get("customer") or user.stripe_customer_id
    terminal_subscription = (
        event_type == "customer.subscription.deleted"
        or (
            event_type == "customer.subscription.updated"
            and data.get("status") in {"canceled", "incomplete_expired"}
        )
    )
    user.stripe_subscription_id = None if terminal_subscription else subscription_id
    if event_created is not None:
        user.stripe_subscription_event_created = max(last_event_created or 0, event_created)
    db.add(user)
    if commit:
        db.commit()
    else:
        db.flush()


def _user_from_billing_event(db: Session, metadata: dict, customer_id: str | None) -> User | None:
    user_id = metadata.get("user_id")
    if user_id:
        try:
            user = db.get(User, int(user_id))
        except (TypeError, ValueError):
            user = None
        if user is not None:
            if (
                customer_id
                and user.stripe_customer_id
                and user.stripe_customer_id != customer_id
            ):
                return None
            return user
    if customer_id:
        return db.execute(select(User).where(User.stripe_customer_id == customer_id)).scalar_one_or_none()
    return None


def _subscription_price_id(subscription: dict) -> str:
    items = (subscription.get("items") or {}).get("data") or []
    if not items:
        return ""
    price = items[0].get("price") or {}
    return price.get("id", "") if isinstance(price, dict) else str(price)

