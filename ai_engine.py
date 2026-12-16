import json
import re
from typing import Any, Dict, List

from config import get_settings

LANG_INSTRUCTIONS = {
    "uz": "Write ALL text strictly in Uzbek (Latin script, proper oʻ/gʻ/sh/ch orthography, zero typos).",
    "ru": "Write ALL text strictly in natural, grammatically flawless Russian.",
    "en": "Write ALL text strictly in clear, executive-grade English.",
}


def _extract_json_array(raw: str) -> List[Dict[str, Any]]:
    text = raw.strip()
    m = re.search(r"```(?:json)?\s*(\[.*\])\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    else:
        start, end = text.find("["), text.rfind("]")
        if start != -1 and end > start:
            text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("AI returned invalid slide array")
    return data


async def generate_slides_ai(topic: str, slide_count: int, lang: str, tone: str = "business") -> List[Dict[str, Any]]:
    settings = get_settings()
    lang_rule = LANG_INSTRUCTIONS.get(lang, LANG_INSTRUCTIONS["en"])
    system_prompt = (
        "You are Dekora AI, a world-class presentation architect. "
        f"{lang_rule} Return ONLY a valid JSON array of {slide_count} slides."
    )
    user_prompt = f"""
Topic: {topic}
Tone: {tone}
Slide count: {slide_count}

Use these exact schemas:
1. Slide 1: {{"layout":"title","badge":"2026","title":"...","subtitle":"..."}}
2. Middle slides (mix layouts):
   - {{"layout":"bullets","title":"...","subtitle":"...","bullets":["...","...","...","..."]}}
   - {{"layout":"two_column","title":"...","left_title":"...","left_bullets":["..."],"right_title":"...","right_bullets":["..."]}}
   - {{"layout":"metrics","title":"...","cards":[{{"value":"+42%","label":"...","note":"..."}}]}}
   - {{"layout":"timeline","title":"...","steps":[{{"step":"01","title":"...","desc":"..."}}]}}
   - {{"layout":"chart","title":"...","chartTitle":"...","categories":["2023","2024","2025","2026"],"values":[24,41,67,92],"takeaways":["..."]}}
3. Last slide: {{"layout":"closing","title":"...","summary":["..."],"cta":"..."}}
"""

    if settings.ai_provider == "gemini" and settings.gemini_api_key:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key)
        resp = await client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.4,
                response_mime_type="application/json",
            ),
        )
        return _extract_json_array(resp.text or "[]")

    if settings.ai_provider == "openai" and settings.openai_api_key:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.openai_api_key)
        resp = await client.chat.completions.create(
            model=settings.openai_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.4,
        )
        return _extract_json_array(resp.choices[0].message.content or "[]")

    raise RuntimeError("AI API key is not configured in .env (GEMINI_API_KEY or OPENAI_API_KEY).")
