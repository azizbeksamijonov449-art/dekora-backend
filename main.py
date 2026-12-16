import base64
import json
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import HTMLResponse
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

# --- P2P Card Transfer & Admin Panel ---
class P2PSubmitRequest(BaseModel):
    plan: str = Field(..., pattern="^(plus|pro)$")
    billing_cycle: str = Field(default="monthly", pattern="^(monthly|yearly)$")
    card_last4: str = Field(default="", max_length=32)
    note: str = Field(default="", max_length=200)


def _require_admin(x_admin_secret: str = Header(default="")):
    if not settings.admin_secret or x_admin_secret != settings.admin_secret:
        raise HTTPException(status_code=403, detail="Admin secret noto'g'ri yoki sozlanmagan")


@app.get("/api/payments/config")
def payment_config():
    return {
        "card_number": settings.payment_card_number,
        "card_holder": settings.payment_card_holder,
        "admin_telegram": settings.admin_telegram_username,
    }


@app.post("/api/payments/p2p-submit")
def submit_p2p_payment(
    req: P2PSubmitRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    amount_uzs = get_plan_amount(req.plan, req.billing_cycle)
    info = f"card:{req.card_last4.strip()} | {req.note.strip()}".strip(" |")
    payment = Payment(
        user_id=user.id,
        provider="card_p2p",
        plan=req.plan,
        billing_cycle=req.billing_cycle,
        amount_uzs=amount_uzs,
        status="pending_review",
        external_tx_id=info[:120] if info else None,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return {
        "payment_id": payment.id,
        "amount_uzs": amount_uzs,
        "status": payment.status,
        "card_number": settings.payment_card_number,
        "card_holder": settings.payment_card_holder,
        "admin_telegram": settings.admin_telegram_username,
    }


@app.get("/api/admin/payments")
def admin_list_payments(
    _: None = Depends(_require_admin),
    db: Session = Depends(get_db),
):
    rows = db.query(Payment).order_by(Payment.created_at.desc()).limit(100).all()
    out = []
    for p in rows:
        u = p.user
        contact = u.email or u.phone or u.telegram or f"User #{u.id}"
        out.append({
            "id": p.id,
            "user_name": u.name,
            "user_contact": contact,
            "provider": p.provider,
            "plan": p.plan,
            "billing_cycle": p.billing_cycle,
            "amount_uzs": p.amount_uzs,
            "status": p.status,
            "note": p.external_tx_id or "",
            "created_at": p.created_at.isoformat() if p.created_at else "",
        })
    return {"payments": out}


@app.post("/api/admin/payments/{payment_id}/approve")
def admin_approve_payment(
    payment_id: int,
    _: None = Depends(_require_admin),
    db: Session = Depends(get_db),
):
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="To'lov topilmadi")
    user = db.query(User).filter(User.id == payment.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
    if payment.status != "paid":
        activate_subscription(user, payment)
        db.commit()
    return {"ok": True, "status": payment.status, "user_plan": user.plan, "user_credits": user.credits}


@app.post("/api/admin/payments/{payment_id}/reject")
def admin_reject_payment(
    payment_id: int,
    _: None = Depends(_require_admin),
    db: Session = Depends(get_db),
):
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="To'lov topilmadi")
    payment.status = "rejected"
    db.commit()
    return {"ok": True, "status": payment.status}


@app.get("/admin", response_class=HTMLResponse)
def admin_page():
    return """<!doctype html>
<html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dekora Admin — To'lovlarni tasdiqlash</title>
<style>
body{font-family:system-ui,-apple-system,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:20px}
.wrap{max-width:860px;margin:0 auto}
.card{background:#111827;border:1px solid #1f2937;border-radius:14px;padding:16px;margin-bottom:14px}
input{background:#0f172a;border:1px solid #334155;color:#fff;padding:10px 12px;border-radius:10px;width:260px}
button{border:0;border-radius:10px;padding:9px 14px;font-weight:700;cursor:pointer}
.btn-p{background:#6366f1;color:#fff}.btn-ok{background:#10b981;color:#fff}.btn-no{background:#ef4444;color:#fff}
.row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.badge{padding:3px 9px;border-radius:999px;font-size:12px;font-weight:700}
.pending_review{background:#f59e0b22;color:#fbbf24}.paid{background:#10b98122;color:#34d399}.rejected{background:#ef444422;color:#f87171}
</style></head><body><div class="wrap">
<h2>🍌 Dekora Admin — Karta to'lovlari</h2>
<div class="card row">
  <div><input id="sec" type="password" placeholder="ADMIN_SECRET parolni kiriting">
  <button class="btn-p" onclick="loadList()">Kirish / Yangilash</button></div>
  <span id="msg" style="font-size:13px;color:#94a3b8"></span>
</div>
<div id="list"></div></div>
<script>
const secEl=document.getElementById('sec');
secEl.value=localStorage.getItem('dekora_admin_sec')||'';
if(secEl.value) loadList();
async function loadList(){
  const s=secEl.value.trim(); if(!s)return;
  localStorage.setItem('dekora_admin_sec',s);
  const r=await fetch('/api/admin/payments',{headers:{'X-Admin-Secret':s}});
  const d=await r.json();
  if(!r.ok){document.getElementById('msg').textContent=d.detail||'Xato';return;}
  document.getElementById('msg').textContent='Yuklandi: '+d.payments.length+' ta';
  document.getElementById('list').innerHTML=d.payments.map(p=>`<div class="card row">
    <div>
      <div><b>#${p.id}</b> • ${p.user_name} (${p.user_contact}) <span class="badge ${p.status}">${p.status}</span></div>
      <div style="font-size:13px;color:#94a3b8;margin-top:4px">Tarif: <b>${p.plan.toUpperCase()}</b> (${p.billing_cycle}) • <b>${p.amount_uzs.toLocaleString()} so'm</b> • Izoh: ${p.note||'-'}</div>
    </div>
    ${p.status==='pending_review'?`<div style="display:flex;gap:8px">
      <button class="btn-ok" onclick="act(${p.id},'approve')">✅ Tasdiqlash</button>
      <button class="btn-no" onclick="act(${p.id},'reject')">❌ Rad etish</button>
    </div>`:''}
  </div>`).join('')||'<div class="card">Hozircha to\'lovlar yo\'q.</div>';
}
async function act(id,type){
  const s=secEl.value.trim();
  await fetch('/api/admin/payments/'+id+'/'+type,{method:'POST',headers:{'X-Admin-Secret':s}});
  loadList();
}
</script></body></html>"""
