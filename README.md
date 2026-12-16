# Dekora Backend (FastAPI + SQLAlchemy + AI + Payme/Click)

Production-ready backend for **Dekora** (UZ / RU / EN AI Presentation Studio).

## Features
- **Auth & 300 🍌 Bonus**: `POST /api/auth/signup` gives every new user **300 banancha** credits + JWT token.
- **Database**: SQLAlchemy (`User`, `Deck`, `Payment` tables) supporting SQLite locally or PostgreSQL in production.
- **Credit Deduction & Paywall**: `POST /api/decks/generate` deducts **25 🍌** per deck and returns `402 Payment Required` when credits `< 25` (unless `plan == "pro"`).
- **Real AI Engine**: Uses Google Gemini (`GEMINI_API_KEY`) or OpenAI (`OPENAI_API_KEY`) to generate structured UZ/RU/EN slide JSON.
- **Payme & Click Payments**:
  - **Plus (Half Access)**: `8 000 soʻm / oy` | `88 000 soʻm / yil (-8%)`
  - **Pro (Full Access)**: `15 000 soʻm / oy` | `165 000 soʻm / yil (-8%)`

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8000
```

Interactive Swagger docs: `http://localhost:8000/docs`
