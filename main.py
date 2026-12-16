import base64
import json
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from ai_engine import generate_slides_ai
from auth import create_access_token, get_current_user, hash_password, verify_password
from config import get_settings
from database import Base, engine, get_db
from models import Deck, Payment, User
from payments import (
    activate_subscription,
    build_click_checkout_url,
    build_payme_checkout_url,
    build_paynet_checkout_url,
    build_uzum_checkout_url,
    get_plan_amount,
    verify_click_signature,
)

Base.metadata.create_all(bind=engine)
settings = get_settings()

app = FastAPI(title="Dekora AI Backend", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Pydantic Schemas ---
class SignUpRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    auth_type: Literal["email", "phone", "telegram"] = "email"
    identifier: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    auth_type: Literal["email", "phone", "telegram"] = "email"
    identifier: str = Field(min_length=3, max_length=255)
    password: str


class GenerateDeckRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=300)
    slide_count: int = Field(default=7, ge=4, le=15)
    lang: Literal["uz", "ru", "en"] = "uz"
    tone: str = "business"


class CheckoutRequest(BaseModel):
    provider: Literal["payme", "click", "uzum", "paynet"]
    plan: Literal["plus", "pro"]
    billing_cycle: Literal["monthly", "yearly"] = "monthly"


class ClickWebhookPayload(BaseModel):
    click_trans_id: str
    service_id: str
    merchant_trans_id: str
    amount: str
    action: str
    sign_time: str
    sign_string: str


def _user_out(u: User) -> dict:
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "phone": u.phone,
        "telegram": u.telegram,
        "credits": u.credits,
        "plan": u.plan,
        "plan_expires_at": u.plan_expires_at.isoformat() if u.plan_expires_at else None,
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "dekora-backend"}


# --- Auth Routes (300 Banancha Sign-Up Bonus) ---
def _normalize_identifier(auth_type: str, identifier: str) -> str:
    val = identifier.strip()
    if auth_type == "email":
        return val.lower()
    if auth_type == "phone":
        return "+" + "".join(ch for ch in val if ch.isdigit())
    return "@" + val.lstrip("@").lower()


@app.post("/api/auth/signup")
def signup(req: SignUpRequest, db: Session = Depends(get_db)):
    ident = _normalize_identifier(req.auth_type, req.identifier)
    col = getattr(User, req.auth_type)
    if db.query(User).filter(col == ident).first():
        raise HTTPException(status_code=400, detail=f"{req.auth_type} already registered")

    kwargs = {"email": None, "phone": None, "telegram": None}
    kwargs[req.auth_type] = ident

    user = User(
        name=req.name.strip(),
        password_hash=hash_password(req.password),
        credits=300,
        plan="free",
        **kwargs,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.id, ident)
    return {"access_token": token, "user": _user_out(user)}


@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    ident = _normalize_identifier(req.auth_type, req.identifier)
    col = getattr(User, req.auth_type)
    user = db.query(User).filter(col == ident).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token(user.id, ident)
    return {"access_token": token, "user": _user_out(user)}


@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"user": _user_out(user)}


# --- Deck Generation (-25 Banancha + Paywall) ---
@app.post("/api/decks/generate")
async def generate_deck(
    req: GenerateDeckRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.plan != "pro" and user.credits < 25:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Bananchalaringiz tugadi (25 🍌 kerak). Plus yoki Pro obunasini faollashtiring.",
        )

    slides = await generate_slides_ai(req.topic, req.slide_count, req.lang, req.tone)

    if user.plan != "pro":
        user.credits -= 25

    deck = Deck(
        user_id=user.id,
        topic=req.topic.strip(),
        lang=req.lang,
        tone=req.tone,
        slides_json=json.dumps(slides, ensure_ascii=False),
    )
    db.add(deck)
    db.commit()
    db.refresh(deck)
    db.refresh(user)

    return {
        "deck_id": deck.id,
        "topic": deck.topic,
        "lang": deck.lang,
        "slides": slides,
        "user": _user_out(user),
    }


@app.get("/api/decks")
def list_decks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(Deck).filter(Deck.user_id == user.id).order_by(Deck.created_at.desc()).limit(30).all()
    return {
        "decks": [
            {
                "id": d.id,
                "topic": d.topic,
                "lang": d.lang,
                "tone": d.tone,
                "slides": json.loads(d.slides_json),
                "created_at": d.created_at.isoformat(),
            }
            for d in rows
        ]
    }


# --- Payments (Payme & Click) ---
@app.post("/api/payments/checkout")
def create_checkout(
    req: CheckoutRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    amount_uzs = get_plan_amount(req.plan, req.billing_cycle)
    payment = Payment(
        user_id=user.id,
        provider=req.provider,
        plan=req.plan,
        billing_cycle=req.billing_cycle,
        amount_uzs=amount_uzs,
        status="pending",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    if req.provider == "payme":
        url = build_payme_checkout_url(payment.id, amount_uzs)
    elif req.provider == "click":
        url = build_click_checkout_url(payment.id, amount_uzs)
    elif req.provider == "uzum":
        url = build_uzum_checkout_url(payment.id, amount_uzs)
    else:
        url = build_paynet_checkout_url(payment.id, amount_uzs)
    return {
        "payment_id": payment.id,
        "amount_uzs": amount_uzs,
        "checkout_url": url,
    }


@app.post("/api/payments/webhook/click")
def click_webhook(payload: ClickWebhookPayload, db: Session = Depends(get_db)):
    if not verify_click_signature(
        payload.click_trans_id,
        payload.service_id,
        payload.merchant_trans_id,
        payload.amount,
        payload.action,
        payload.sign_time,
        payload.sign_string,
    ):
        return {"error": -1, "error_note": "SIGN CHECK FAILED"}

    payment = db.query(Payment).filter(Payment.id == int(payload.merchant_trans_id)).first()
    if not payment:
        return {"error": -5, "error_note": "Order not found"}

    if payload.action == "1" and payment.status != "paid":
        user = db.query(User).filter(User.id == payment.user_id).first()
        if user:
            payment.external_tx_id = payload.click_trans_id
            activate_subscription(user, payment)
            db.commit()

    return {
        "click_trans_id": payload.click_trans_id,
        "merchant_trans_id": payload.merchant_trans_id,
        "error": 0,
        "error_note": "Success",
    }


@app.post("/api/payments/webhook/payme")
def payme_webhook(body: dict, authorization: str = Header(default=""), db: Session = Depends(get_db)):
    expected = base64.b64encode(f"Paycom:{settings.payme_secret_key}".encode()).decode()
    if authorization != f"Basic {expected}":
        return {"error": {"code": -32504, "message": "Unauthorized"}}

    method = body.get("method")
    params = body.get("params", {})
    order_id = int(params.get("account", {}).get("order_id", 0) or 0)

    if method == "PerformTransaction":
        payment = db.query(Payment).filter(Payment.id == order_id).first()
        if not payment:
            return {"error": {"code": -31050, "message": "Order not found"}}
        if payment.status != "paid":
            user = db.query(User).filter(User.id == payment.user_id).first()
            if user:
                payment.external_tx_id = str(params.get("id", ""))
                activate_subscription(user, payment)
                db.commit()
        return {"result": {"transaction": str(payment.id), "state": 2}}

    return {"result": {"allow": True}}


@app.post("/api/payments/webhook/uzum")
def uzum_webhook(body: dict, db: Session = Depends(get_db)):
    order_id = int(body.get("order_id", 0) or 0)
    payment = db.query(Payment).filter(Payment.id == order_id).first()
    if not payment:
        return {"status": "FAILED", "error": "Order not found"}
    if payment.status != "paid":
        user = db.query(User).filter(User.id == payment.user_id).first()
        if user:
            payment.external_tx_id = str(body.get("transId", ""))
            activate_subscription(user, payment)
            db.commit()
    return {"status": "OK", "serviceId": settings.uzum_service_id}


@app.post("/api/payments/webhook/paynet")
def paynet_webhook(body: dict, db: Session = Depends(get_db)):
    order_id = int(body.get("order_id", 0) or 0)
    payment = db.query(Payment).filter(Payment.id == order_id).first()
    if not payment:
        return {"status": "error", "message": "Order not found"}
    if payment.status != "paid":
        user = db.query(User).filter(User.id == payment.user_id).first()
        if user:
            payment.external_tx_id = str(body.get("transaction_id", ""))
            activate_subscription(user, payment)
            db.commit()
    return {"status": "ok"}
