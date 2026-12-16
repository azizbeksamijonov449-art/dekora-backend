import base64
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Tuple

from config import get_settings
from models import Payment, User

# Pricing in UZS (Plus = Half Access, Pro = Full Access, Yearly = -8%)
PLAN_PRICES_UZS = {
    ("plus", "monthly"): 8000,
    ("plus", "yearly"): 88000,
    ("pro", "monthly"): 15000,
    ("pro", "yearly"): 165000,
}


def get_plan_amount(plan: str, billing_cycle: str) -> int:
    key = (plan.lower(), billing_cycle.lower())
    if key not in PLAN_PRICES_UZS:
        raise ValueError("Invalid plan or billing_cycle")
    return PLAN_PRICES_UZS[key]


def build_payme_checkout_url(payment_id: int, amount_uzs: int) -> str:
    settings = get_settings()
    amount_tiyin = amount_uzs * 100
    params = f"m={settings.payme_merchant_id};ac.order_id={payment_id};a={amount_tiyin}"
    encoded = base64.b64encode(params.encode("utf-8")).decode("utf-8")
    return f"https://checkout.paycom.uz/{encoded}"


def build_click_checkout_url(payment_id: int, amount_uzs: int) -> str:
    settings = get_settings()
    return (
        f"https://my.click.uz/services/pay"
        f"?service_id={settings.click_service_id}"
        f"&merchant_id={settings.click_merchant_id}"
        f"&amount={amount_uzs}"
        f"&transaction_param={payment_id}"
    )


def build_uzum_checkout_url(payment_id: int, amount_uzs: int) -> str:
    settings = get_settings()
    return f"https://www.apelsin.uz/open-service?serviceId={settings.uzum_service_id}&order_id={payment_id}&amount={amount_uzs * 100}"


def build_paynet_checkout_url(payment_id: int, amount_uzs: int) -> str:
    settings = get_settings()
    return f"https://paynet.uz/pay?service_id={settings.paynet_service_id}&order_id={payment_id}&amount={amount_uzs}"


def verify_click_signature(
    click_trans_id: str,
    service_id: str,
    merchant_trans_id: str,
    amount: str,
    action: str,
    sign_time: str,
    sign_string: str,
) -> bool:
    settings = get_settings()
    raw = f"{click_trans_id}{service_id}{settings.click_secret_key}{merchant_trans_id}{amount}{action}{sign_time}"
    expected = hashlib.md5(raw.encode("utf-8")).hexdigest()
    return expected == sign_string


def activate_subscription(user: User, payment: Payment) -> Tuple[User, Payment]:
    payment.status = "paid"
    days = 365 if payment.billing_cycle == "yearly" else 30
    user.plan = payment.plan
    user.plan_expires_at = datetime.now(timezone.utc) + timedelta(days=days)
    if payment.plan == "plus":
        user.credits += 1000
    return user, payment
