import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_expire_hours: int
    ai_provider: str
    gemini_api_key: str
    gemini_model: str
    openai_api_key: str
    openai_model: str
    payme_merchant_id: str
    payme_secret_key: str
    click_service_id: str
    click_merchant_id: str
    click_secret_key: str
    uzum_service_id: str
    paynet_service_id: str
    cors_origins: list[str]
    payment_card_number: str
    payment_card_holder: str
    admin_telegram_username: str
    admin_secret: str


def get_settings() -> Settings:
    raw_origins = os.getenv("CORS_ORIGINS", "*").strip()
    origins = [o.strip() for o in raw_origins.split(",") if o.strip()] or ["*"]
    return Settings(
        database_url=os.getenv("DATABASE_URL", "sqlite:///./dekora.db"),
        jwt_secret=os.getenv("JWT_SECRET", "dev-secret-change-in-production"),
        jwt_expire_hours=int(os.getenv("JWT_EXPIRE_HOURS", "168")),
        ai_provider=os.getenv("AI_PROVIDER", "gemini").strip().lower(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip(),
        payme_merchant_id=os.getenv("PAYME_MERCHANT_ID", "").strip(),
        payme_secret_key=os.getenv("PAYME_SECRET_KEY", "").strip(),
        click_service_id=os.getenv("CLICK_SERVICE_ID", "").strip(),
        click_merchant_id=os.getenv("CLICK_MERCHANT_ID", "").strip(),
        click_secret_key=os.getenv("CLICK_SECRET_KEY", "").strip(),
        uzum_service_id=os.getenv("UZUM_SERVICE_ID", "").strip(),
        paynet_service_id=os.getenv("PAYNET_SERVICE_ID", "").strip(),
        cors_origins=origins,
        payment_card_number=os.getenv("PAYMENT_CARD_NUMBER", "").strip(),
        payment_card_holder=os.getenv("PAYMENT_CARD_HOLDER", "").strip(),
        admin_telegram_username=os.getenv("ADMIN_TELEGRAM_USERNAME", "").strip().lstrip("@"),
        admin_secret=os.getenv("ADMIN_SECRET", "").strip(),
    )
