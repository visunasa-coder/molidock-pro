import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import threading
from types import SimpleNamespace
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import DockingJob, Plan, StripeWebhookEvent, User
from app.routers.billing import apply_stripe_event
from app.services import subscriptions
from app.services.subscriptions import ensure_can_start_job, ensure_can_start_jobs, monthly_job_limit


def setup_database():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine)
    user = User(email="billing@example.org", password_hash="test", plan=Plan.pro)
    session.add(user)
    session.commit()
    session.refresh(user)
    return engine, session, user


def settings():
    return SimpleNamespace(
        stripe_pro_price_id="price_pro_test",
        stripe_lab_price_id="price_lab_test",
    )


def test_subscription_update_sets_plan_from_configured_price_and_status():
    engine, db, user = setup_database()
    try:
        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_lab",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "items": {"data": [{"price": {"id": "price_lab_test"}}]},
            },
        )
        db.refresh(user)
        assert user.plan is Plan.lab
        assert user.stripe_customer_id == "cus_test"
        assert monthly_job_limit(user) >= 1000
    finally:
        db.close()
        engine.dispose()


def test_canceled_or_unpaid_subscription_returns_to_free_entitlement():
    engine, db, user = setup_database()
    try:
        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_past_due",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
                "status": "past_due",
                "items": {"data": [{"price": {"id": "price_pro_test"}}]},
            },
        )
        db.refresh(user)
        assert user.plan is Plan.free

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.deleted",
            {"id": "sub_past_due", "customer": "cus_test", "metadata": {"user_id": str(user.id)}},
        )
        db.refresh(user)
        assert user.plan is Plan.free
    finally:
        db.close()
        engine.dispose()


def test_subscription_downgrade_and_period_end_cancellation_update_entitlements():
    engine, db, user = setup_database()
    try:
        user.plan = Plan.lab
        user.stripe_customer_id = "cus_test"
        user.stripe_subscription_id = "sub_current"
        db.commit()

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_current",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "cancel_at_period_end": True,
                "items": {"data": [{"price": {"id": "price_pro_test"}}]},
            },
            event_created=100,
        )
        db.refresh(user)
        assert user.plan is Plan.pro
        assert user.stripe_subscription_id == "sub_current"
        assert monthly_job_limit(user) == 100

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.deleted",
            {
                "id": "sub_current",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
            },
            event_created=101,
        )
        db.refresh(user)
        assert user.plan is Plan.free
        assert user.stripe_subscription_id is None
        assert user.stripe_subscription_event_created == 101
    finally:
        db.close()
        engine.dispose()


def test_checkout_completion_requires_paid_subscription_and_configured_plan():
    engine, db, user = setup_database()
    try:
        user.plan = Plan.free
        db.commit()
        common = {
            "customer": "cus_test",
            "metadata": {"user_id": str(user.id), "plan": "pro"},
            "mode": "subscription",
            "subscription": "sub_test",
        }
        apply_stripe_event(db, settings(), "checkout.session.completed", {**common, "payment_status": "unpaid"})
        db.refresh(user)
        assert user.plan is Plan.free

        apply_stripe_event(db, settings(), "checkout.session.completed", {**common, "payment_status": "paid"})
        db.refresh(user)
        assert user.plan is Plan.pro
        assert user.stripe_customer_id == "cus_test"
        assert user.stripe_subscription_id == "sub_test"
    finally:
        db.close()
        engine.dispose()


def test_subscription_event_with_mismatched_customer_cannot_change_entitlement():
    engine, db, user = setup_database()
    try:
        user.plan = Plan.free
        user.stripe_customer_id = "cus_expected"
        db.commit()

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_unrelated",
                "customer": "cus_unrelated",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "items": {"data": [{"price": {"id": "price_lab_test"}}]},
            },
        )

        db.refresh(user)
        assert user.plan is Plan.free
        assert user.stripe_customer_id == "cus_expected"
    finally:
        db.close()
        engine.dispose()


def test_subscription_webhook_ordering_ignores_old_subscription_events():
    engine, db, user = setup_database()
    try:
        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_current",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "items": {"data": [{"price": {"id": "price_lab_test"}}]},
            },
            event_created=200,
        )
        db.refresh(user)
        assert user.plan is Plan.lab
        assert user.stripe_subscription_id == "sub_current"

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.deleted",
            {"id": "sub_old", "customer": "cus_test", "metadata": {"user_id": str(user.id)}},
            event_created=201,
        )
        db.refresh(user)
        assert user.plan is Plan.lab
        assert user.stripe_subscription_id == "sub_current"

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.deleted",
            {"id": "sub_current", "customer": "cus_test", "metadata": {"user_id": str(user.id)}},
            event_created=202,
        )
        db.refresh(user)
        assert user.plan is Plan.free
        assert user.stripe_subscription_id is None

        apply_stripe_event(
            db,
            settings(),
            "customer.subscription.updated",
            {
                "id": "sub_current",
                "customer": "cus_test",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "items": {"data": [{"price": {"id": "price_pro_test"}}]},
            },
            event_created=201,
        )
        db.refresh(user)
        assert user.plan is Plan.free
        assert user.stripe_subscription_id is None
        assert user.stripe_subscription_event_created == 202
    finally:
        db.close()
        engine.dispose()


def test_checkout_and_portal_routes_use_stripe_sessions(monkeypatch):
    from app.routers import billing

    engine, db, user = setup_database()
    calls = []

    def create_checkout(**kwargs):
        calls.append(("checkout", kwargs))
        return SimpleNamespace(url="https://checkout.example.test/session")

    def create_portal(**kwargs):
        calls.append(("portal", kwargs))
        return SimpleNamespace(url="https://billing.example.test/session")

    fake_stripe = SimpleNamespace(
        api_key=None,
        checkout=SimpleNamespace(Session=SimpleNamespace(create=create_checkout)),
        billing_portal=SimpleNamespace(Session=SimpleNamespace(create=create_portal)),
    )
    monkeypatch.setitem(__import__("sys").modules, "stripe", fake_stripe)
    monkeypatch.setattr(
        billing,
        "get_settings",
        lambda: SimpleNamespace(
            stripe_secret_key="sk_test_local_only",
            stripe_webhook_secret="whsec_local_only",
            stripe_pro_price_id="price_pro_test",
            stripe_lab_price_id="price_lab_test",
            frontend_base_url="https://frontend.example.test",
        ),
    )
    try:
        user.plan = Plan.free
        db.add(user)
        db.commit()
        checkout = billing.create_checkout("pro", db, user)
        assert checkout["checkout_url"] == "https://checkout.example.test/session"
        assert calls[0][1]["line_items"] == [{"price": "price_pro_test", "quantity": 1}]

        user.stripe_customer_id = "cus_existing"
        portal = billing.create_billing_portal(user)
        assert portal["portal_url"] == "https://billing.example.test/session"
        assert calls[1][1]["customer"] == "cus_existing"

        user.plan = Plan.pro
        with pytest.raises(HTTPException) as error:
            billing.create_checkout("lab", db, user)
        assert error.value.status_code == 409
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("event", [{"type": "customer.subscription.updated"}, {"type": "x", "data": {"object": []}}])
def test_signed_malformed_webhook_event_returns_400(monkeypatch, event):
    from app.routers import billing

    engine, db, _user = setup_database()
    fake_stripe = SimpleNamespace(
        Webhook=SimpleNamespace(construct_event=lambda *_args: event),
    )
    monkeypatch.setitem(__import__("sys").modules, "stripe", fake_stripe)
    monkeypatch.setattr(
        billing,
        "get_settings",
        lambda: SimpleNamespace(
            stripe_secret_key="sk_test_local_only",
            stripe_webhook_secret="whsec_local_only",
        ),
    )

    async def stream():
        yield b"signed payload"

    request = SimpleNamespace(stream=stream, headers={"stripe-signature": "valid-test-signature"})
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(billing.stripe_webhook(request, db))
        assert error.value.status_code == 400
        assert error.value.detail == "Malformed Stripe webhook event"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize(
    ("headers", "chunks", "expected_status"),
    [
        ({"content-length": "1048577"}, [], 413),
        ({}, [b"x" * (1024 * 1024), b"y"], 413),
        ({"content-length": "not-a-number"}, [], 400),
    ],
)
def test_stripe_webhook_rejects_invalid_or_oversized_payload_before_verification(
    monkeypatch, headers, chunks, expected_status
):
    from app.routers import billing

    engine, db, _user = setup_database()
    verification_calls = []

    async def stream():
        for chunk in chunks:
            yield chunk

    fake_stripe = SimpleNamespace(
        Webhook=SimpleNamespace(construct_event=lambda *_args: verification_calls.append(True)),
    )
    monkeypatch.setitem(__import__("sys").modules, "stripe", fake_stripe)
    monkeypatch.setattr(
        billing,
        "get_settings",
        lambda: SimpleNamespace(
            stripe_secret_key="sk_test_local_only",
            stripe_webhook_secret="whsec_local_only",
        ),
    )
    request = SimpleNamespace(
        stream=stream,
        headers={"stripe-signature": "valid-test-signature", **headers},
    )
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(billing.stripe_webhook(request, db))
        assert error.value.status_code == expected_status
        assert verification_calls == []
    finally:
        db.close()
        engine.dispose()


def test_stripe_webhook_rolls_back_event_ledger_when_entitlement_update_fails(monkeypatch):
    from app.routers import billing

    engine, db, user = setup_database()
    event = {
        "id": "evt_atomic_failure",
        "type": "customer.subscription.updated",
        "created": 1_800_000_000,
        "data": {
            "object": {
                "id": "sub_atomic",
                "customer": "cus_atomic",
                "metadata": {"user_id": str(user.id)},
                "status": "active",
                "items": {"data": [{"price": {"id": "price_pro_test"}}]},
            }
        },
    }
    fake_stripe = SimpleNamespace(
        Webhook=SimpleNamespace(construct_event=lambda *_args: event),
    )
    monkeypatch.setitem(__import__("sys").modules, "stripe", fake_stripe)
    monkeypatch.setattr(
        billing,
        "get_settings",
        lambda: SimpleNamespace(
            stripe_secret_key="sk_test_local_only",
            stripe_webhook_secret="whsec_local_only",
            stripe_pro_price_id="price_pro_test",
            stripe_lab_price_id="price_lab_test",
        ),
    )

    def fail_entitlement_update(*_args, **_kwargs):
        raise RuntimeError("simulated entitlement update failure")

    monkeypatch.setattr(billing, "apply_stripe_event", fail_entitlement_update)

    async def stream():
        yield b"signed payload"

    request = SimpleNamespace(stream=stream, headers={"stripe-signature": "valid-test-signature"})
    try:
        with pytest.raises(RuntimeError, match="simulated entitlement update failure"):
            asyncio.run(billing.stripe_webhook(request, db))
        assert db.get(StripeWebhookEvent, "evt_atomic_failure") is None
    finally:
        db.close()
        engine.dispose()


def test_locked_job_quota_check_accounts_for_all_requested_jobs(monkeypatch):
    engine, db, user = setup_database()
    monkeypatch.setattr(
        subscriptions,
        "get_settings",
        lambda: SimpleNamespace(free_monthly_jobs=1, pro_monthly_jobs=2, lab_monthly_jobs=10),
    )
    db.add(DockingJob(
        user_id=user.id,
        protein_name="Target",
        ligand_name="Existing job",
        work_dir="/test/existing-job",
    ))
    db.commit()
    try:
        ensure_can_start_job(db, user)
        with pytest.raises(HTTPException) as error:
            ensure_can_start_jobs(db, user, requested_jobs=2)
        assert error.value.status_code == 402
        assert "1/2 used; 2 requested" in error.value.detail
    finally:
        db.close()
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("MOLIDOCK_TEST_POSTGRES_URL"),
    reason="Set MOLIDOCK_TEST_POSTGRES_URL to an isolated local PostgreSQL test database",
)
def test_postgres_quota_lock_serializes_concurrent_submissions(monkeypatch):
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["MOLIDOCK_TEST_POSTGRES_URL"])
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.database != "molidock_stage1_test":
        pytest.fail("PostgreSQL concurrency test requires loopback DB molidock_stage1_test")

    engine = create_engine(url)
    monkeypatch.setattr(
        subscriptions,
        "get_settings",
        lambda: SimpleNamespace(free_monthly_jobs=0, pro_monthly_jobs=1, lab_monthly_jobs=10),
    )
    email = f"quota-race-{uuid.uuid4()}@example.org"
    barrier = threading.Barrier(2)
    user_id = None
    try:
        with Session(engine) as setup:
            user = User(email=email, password_hash="test", plan=Plan.pro)
            setup.add(user)
            setup.commit()
            user_id = user.id

        def submit_job() -> str:
            with Session(engine) as session:
                user = session.get(User, user_id)
                assert user is not None
                barrier.wait(timeout=10)
                try:
                    ensure_can_start_job(session, user)
                    session.add(
                        DockingJob(
                            user_id=user_id,
                            protein_name="Test receptor",
                            ligand_name="Test ligand",
                            work_dir=f"/isolated-test/{uuid.uuid4()}",
                        )
                    )
                    session.commit()
                    return "accepted"
                except HTTPException as exc:
                    session.rollback()
                    if exc.status_code == 402:
                        return "quota-rejected"
                    raise

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(submit_job) for _ in range(2)]
            results = sorted(future.result(timeout=20) for future in futures)

        assert results == ["accepted", "quota-rejected"]
    finally:
        with Session(engine) as cleanup:
            if user_id is not None:
                cleanup.query(DockingJob).filter(DockingJob.user_id == user_id).delete()
                user = cleanup.get(User, user_id)
                if user is not None:
                    cleanup.delete(user)
            cleanup.commit()
        engine.dispose()
