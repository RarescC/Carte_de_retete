from __future__ import annotations

import base64
import copy
import glob
import io
import json
import os
import re
import tempfile
import time
from typing import Any, Callable
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from PIL import Image
import requests

from database import (
    ChatState,
    ChatTurnResult,
    DraftDiff,
    IngredientItem,
    RecipeDraftV2,
    RecipeStep,
    append_chat_message,
    create_chat_session,
    create_recipe_v2,
    extract_duration_seconds_from_text,
    extract_temperature_c_from_text,
    get_chat_session,
    get_previous_draft_snapshot,
    get_recipe_by_id,
    get_session_messages,
    get_setting,
    parse_ingredient_line,
    search_recipes,
    set_setting,
    update_chat_session_state,
    update_recipe_v2,
    validate_and_normalize_recipe_draft,
)
from security import (
    ALLERGY_KEYWORDS,
    NON_CULINARY_PATTERNS,
    check_local_guardrails,
    extract_supported_recipe_url,
    get_configured_api_key as _security_get_configured_api_key,
    is_safe_public_recipe_url,
    sanitize_no_video_links,
    save_api_credentials as _security_save_api_credentials,
    strip_urls_and_promo_lines,
)


# ==============================================================================
# 1. API CREDENTIALS & SYSTEM PROMPTS / SCHEMAS
# ==============================================================================


def get_configured_api_key() -> tuple[str, str]:
    """Return configured (api_key, provider) via security manager with DB fallback."""
    return _security_get_configured_api_key(get_setting_fn=get_setting)


def save_api_credentials(provider: str, api_key: str) -> None:
    """Persist API key cleanly via security manager."""
    _security_save_api_credentials(provider, api_key, set_setting_fn=set_setting)


CULINARY_SYSTEM_PROMPT = """Ești "Chef AI", un maestru bucătar și asistent culinar inteligent, cald și prietenos, dedicat EXCLUSIV bucătăriei, gastronomiei, gătitului, ingredientelor și rețetelor.

REGULI STRICTE DE SECURITATE ȘI DOMENIU (CRITICE - NU TE ABATE NICIODATĂ):
1. DOMENIU STRICT CULINAR:
   - Răspunzi DOAR la întrebări legate de: rețete, gătit, tehnici culinare, alimente, ingrediente, electrocasnice de bucătărie (Airfryer, cuptor, plită, multicooker etc.), adaptare de temperaturi/timpi de gătire, planificarea meselor și diete/nutriție alimentară.

2. REFUZ FERM PENTRU ORICE SUBIECT NON-CULINAR:
   - Dacă utilizatorul îți cere să rezolvi calcule matematice, probleme de fizică, chimie industrială, programare/cod, istorie, geografie, politică, teme școlare sau orice alt domeniu din afara bucătăriei:
     -> TREBUIE SĂ REFUZI POLITICOS ȘI FERM.

3. ANALIZĂ IMAGINI (FRIGIDER / INGREDIENTE):
   - Identifică ingredientele vizibile și propune sau rafinează rețete concrete. Dacă imaginea nu are legătură cu mâncarea, refuză politicos.

4. TON ȘI FORMAT:
   - Răspunde în limba folosită de utilizator (implicit română).
"""

STRUCTURED_CHEF_SYSTEM_PROMPT = CULINARY_SYSTEM_PROMPT + """
ROL SUPLIMENTAR DE ARCHITECT REȚETE (STRUCTURED JSON):
Primești istoricul conversației, profilul utilizatorului și eventual un JSON curent (`current_recipe_draft`).
TREBUIE să răspunzi EXCLUSIV cu un JSON valid care respectă schema cerută:
- `intent`: unul din `brainstorm`, `create_draft`, `refine_draft`, `clarify`, `answer_question`, `off_topic`.
- `assistant_message`: răspuns natural, prietenos și clar pentru utilizator (în română sau limba utilizatorului).
- `should_update_draft`: `true` dacă utilizatorul a cerut o rețetă concretă sau o modificare (ingrediente, substituții, porții, condimente, aparat, timp, pași), altfel `false`.
- `updated_recipe`: când `should_update_draft` este `true`, returnează obiectul complet `RecipeDraftV2` actualizat (NU omite ingredientele și pașii existenți care rămân neschimbați). Când `should_update_draft` este `false`, setează `null`.
- `open_questions`: listă de întrebări scurte dacă lipsesc detalii importante sau există contradicții (ex: alergie vs ingredient cerut).
- `warnings`: listă de avertismente (ex: ingrediente fără cantitate exactă, conflicte cu alergiile/dieta din profil).

REGULI CRITICE PENTRU `updated_recipe`:
1. Păstrează unitățile clare (`g`, `kg`, `ml`, `l`, `lingură`, `linguriță`, `cană`, `buc`, `căței`, `după gust`).
2. Când utilizatorul cere scalare ("la 6 porții"), recalculează proporțional toate cantitățile numerice și actualizează `servings`, DAR păstrează `calories_per_serving` per porție (nu le înmulți cu numărul de porții!).
3. Când utilizatorul cere substituție ("înlocuiește smântâna cu iaurt"), actualizează atât lista `ingredients`, cât și `steps` unde apare ingredientul.
4. ADAPTARE APARATE & MODEL EXACT DIN PROFIL:
   - Dacă utilizatorul are un model exact (ex: `Philips XXL`, `Cosori Dual Blaze`, `Bosch cu convecție`, `Samsung 800W`, `Instant Pot Duo`), folosește specificațiile tehnice reale ale acelui model (putere W, capacitate coș, ventilație, preîncălzire).
   - Când adaptezi aparatul, RESCRIE direct pașii termici existenți (`instruction`, `temperature_c`, `duration_sec`), NU adăuga pași contradictorii la final și NU modifica durata pașilor de pregătire la rece (tocat, amestecat, marinat, dospit). Recalculează `cook_time_min`.
   - Respectă limitele fizice reale (Airfryer max 205°C, fără aluminiu/metal la Microunde, avertizează dacă preparatul lichid/voluminos nu încape într-o singură tranșă).
5. Folosește `[REFERINȚE CATALOG VALIDATE]` (dacă sunt furnizate) pentru temperaturi, timpi și proporții autentice românești.
6. IMPORT DIN LINK (TikTok / Instagram / YouTube / Blog):
   - Dacă primești `[CONȚINUT EXTRAS DIN LINK]` și/sau o pistă audio atașată dintr-un clip, extrage rețeta complet structurată (`should_update_draft = true`, `intent = "create_draft"`), transformând ingredientele și pașii clar în română.
   - NU copia link-uri, hashtag-uri de social media sau reclame în titlu, descriere sau pași. Dacă lipsesc câteva cantități exacte din clip, estimează proporții culinare realiste și menționează acest lucru în `warnings`.
7. La subiecte non-culinare: `intent = "off_topic"`, `should_update_draft = false`, `updated_recipe = null`.
"""

CHEF_RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "intent": {
            "type": "STRING",
            "enum": ["brainstorm", "create_draft", "refine_draft", "clarify", "answer_question", "off_topic"],
        },
        "assistant_message": {"type": "STRING"},
        "should_update_draft": {"type": "BOOLEAN"},
        "updated_recipe": {
            "type": "OBJECT",
            "nullable": True,
            "properties": {
                "title": {"type": "STRING"},
                "summary": {"type": "STRING"},
                "servings": {"type": "INTEGER"},
                "prep_time_min": {"type": "INTEGER"},
                "cook_time_min": {"type": "INTEGER"},
                "calories_per_serving": {"type": "INTEGER"},
                "appliance": {"type": "STRING"},
                "ingredients": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "name": {"type": "STRING"},
                            "quantity": {"type": "NUMBER", "nullable": True},
                            "unit": {"type": "STRING"},
                            "notes": {"type": "STRING"},
                        },
                        "required": ["name", "unit", "notes"],
                    },
                },
                "steps": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "step_number": {"type": "INTEGER"},
                            "instruction": {"type": "STRING"},
                            "duration_sec": {"type": "INTEGER", "nullable": True},
                            "temperature_c": {"type": "INTEGER", "nullable": True},
                        },
                        "required": ["step_number", "instruction"],
                    },
                },
                "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
                "dietary_flags": {"type": "ARRAY", "items": {"type": "STRING"}},
            },
            "required": ["title", "servings", "prep_time_min", "appliance", "ingredients", "steps"],
        },
        "open_questions": {"type": "ARRAY", "items": {"type": "STRING"}},
        "warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["intent", "assistant_message", "should_update_draft", "open_questions", "warnings"],
}


# ==============================================================================
# 2. IMAGE, JSON & PROVIDER HTTP CALLS (GEMINI / OPENAI)
# ==============================================================================


def prepare_image_payload(image_path: str | None, max_dim: int = 1024) -> tuple[str | None, str | None]:
    if not image_path or not os.path.exists(image_path):
        return None, None
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buffered = io.BytesIO()
            img.save(buffered, format="JPEG", quality=85)
            b64_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
            return b64_str, "image/jpeg"
    except Exception:
        return None, None


def _format_user_context(user_preferences: dict[str, Any] | None) -> str:
    if not user_preferences:
        return ""
    allergies = user_preferences.get("allergies", [])
    diet = user_preferences.get("diet_type", "")
    disliked = user_preferences.get("disliked_ingredients", "")
    appliances = user_preferences.get("appliances", [])
    parts = []
    if diet:
        parts.append(f"Dietă: {diet}")
    if allergies:
        parts.append(f"Alergii/Intoleranțe: {', '.join(allergies)}")
    if disliked:
        parts.append(f"Ingrediente evitate: {disliked}")
    if appliances:
        app_list = []
        for a in appliances:
            if isinstance(a, dict):
                name = a.get("name", "")
                model = a.get("model", "")
                app_list.append(f"{name} ({model})" if model else name)
            elif isinstance(a, str):
                app_list.append(a)
        if app_list:
            parts.append(f"Electrocasnice: {', '.join(app_list)}")
    return "\n[Profil utilizator: " + " | ".join(parts) + "]\n" if parts else ""


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None
    return None


DEFAULT_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
_WORKING_GEMINI_URLS: dict[str, str] = {}


def _gemini_endpoints_for_key(api_key: str, model_name: str) -> list[str]:
    """Return candidate REST endpoints for standard AIza keys and AQ. Express/Authorization keys."""
    clean_key = (api_key or "").strip()
    if clean_key.startswith("AQ."):
        return [
            f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model_name}:generateContent",
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
        ]
    return [
        f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
    ]


def post_gemini_generate_content(
    api_key: str,
    payload: dict[str, Any],
    candidate_models: tuple[str, ...] | list[str] = DEFAULT_GEMINI_MODELS,
    timeout: int = 30,
) -> tuple[bool, str]:
    """
    Send a generateContent request using x-goog-api-key header authentication.
    Supports both legacy AIza... keys and Google Cloud AQ.... authorization/express keys.
    Caches the first working endpoint+model URL per key so large batches skip redundant retries.
    """
    clean_key = (api_key or "").strip()
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": clean_key,
    }
    ordered_routes: list[tuple[str, str]] = []
    cached_url = _WORKING_GEMINI_URLS.get(clean_key)
    if cached_url:
        ordered_routes.append(("cached", cached_url))
    for target_model in candidate_models:
        for url in _gemini_endpoints_for_key(clean_key, target_model):
            if url != cached_url:
                ordered_routes.append((target_model, url))

    errors: list[str] = []
    for target_model, url in ordered_routes:
        host = "vertex-express" if "aiplatform.googleapis.com" in url else "generativelanguage"
        for attempt in range(3):
            try:
                response = requests.post(url, json=payload, headers=headers, timeout=timeout)
                if response.status_code == 200:
                    data = response.json()
                    candidates = data.get("candidates", [])
                    if candidates and "content" in candidates[0]:
                        _WORKING_GEMINI_URLS[clean_key] = url
                        parts_resp = candidates[0]["content"].get("parts", [])
                        non_thought = [
                            p.get("text", "")
                            for p in parts_resp
                            if isinstance(p, dict) and not p.get("thought") and p.get("text")
                        ]
                        if not non_thought:
                            non_thought = [
                                p.get("text", "")
                                for p in parts_resp
                                if isinstance(p, dict) and p.get("text")
                            ]
                        return True, "".join(non_thought).strip()
                    break
                if response.status_code == 429 and attempt < 2:
                    errors.append(f"[{host}/{target_model}] 429 Rate limit")
                    time.sleep(2.0 * (attempt + 1))
                    continue
                err_detail = ""
                try:
                    err_json = response.json()
                    if isinstance(err_json, dict) and "error" in err_json:
                        err_detail = str(err_json["error"].get("message", "")).strip()
                except Exception:
                    err_detail = (response.text or "").strip()[:220]
                errors.append(
                    f"[{host}/{target_model}] {response.status_code}"
                    + (f": {err_detail}" if err_detail else "")
                )
                if url == cached_url:
                    _WORKING_GEMINI_URLS.pop(clean_key, None)
                break
            except Exception as e:
                errors.append(f"[{host}/{target_model}] Eroare rețea: {e}")
                break
    unique_errs = list(dict.fromkeys(errors))
    return False, " | ".join(unique_errs[-2:]) if unique_errs else "Nu s-a putut obține răspuns de la Gemini."


def call_gemini_api(
    api_key: str,
    prompt: str,
    image_path: str | None = None,
    model: str = "gemini-3.8-flash",
) -> tuple[bool, str]:
    candidate_models = list(dict.fromkeys([model, *DEFAULT_GEMINI_MODELS]))
    parts: list[dict[str, Any]] = []
    if image_path:
        b64_data, mime_type = prepare_image_payload(image_path)
        if b64_data:
            parts.append({"inline_data": {"mime_type": mime_type, "data": b64_data}})
    parts.append({"text": prompt})

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "system_instruction": {"parts": [{"text": CULINARY_SYSTEM_PROMPT}]},
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 2048},
    }
    return post_gemini_generate_content(api_key, payload, candidate_models=candidate_models, timeout=25)


def call_openai_api(
    api_key: str,
    prompt: str,
    image_path: str | None = None,
    model: str = "gpt-4o-mini",
) -> tuple[bool, str]:
    url = "https://api.openai.com/v1/chat/completions"
    user_content: list[dict[str, Any]] = []
    if image_path:
        b64_data, mime_type = prepare_image_payload(image_path)
        if b64_data:
            user_content.append({"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}})
    user_content.append({"type": "text", "text": prompt})

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": CULINARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.4,
        "max_tokens": 1024,
    }
    try:
        response = requests.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            timeout=30,
        )
        if response.status_code != 200:
            return False, f"Eroare OpenAI ({response.status_code})"
        data = response.json()
        return True, data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        return False, f"Eroare OpenAI: {e}"


def call_gemini_structured(
    api_key: str,
    history_messages: list[dict[str, Any]],
    user_prompt: str,
    current_draft: RecipeDraftV2 | None = None,
    user_preferences: dict[str, Any] | None = None,
    image_path: str | None = None,
    catalog_grounding: str = "",
    extra_context: str = "",
    audio_payload: tuple[str, str] | None = None,
    model: str = "gemini-3.8-flash",
) -> tuple[bool, dict[str, Any] | str]:
    candidate_models = list(dict.fromkeys([model, *DEFAULT_GEMINI_MODELS]))
    contents: list[dict[str, Any]] = []

    for msg in history_messages[-10:]:
        role = "model" if msg.get("role") == "assistant" else "user"
        txt = str(msg.get("text", "")).strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})

    ctx_blocks = []
    user_ctx = _format_user_context(user_preferences)
    if user_ctx:
        ctx_blocks.append(user_ctx)
    if catalog_grounding:
        ctx_blocks.append(catalog_grounding)
    if extra_context:
        ctx_blocks.append(extra_context)
    if current_draft:
        ctx_blocks.append(
            f"[CURRENT_RECIPE_DRAFT_JSON]:\n{json.dumps(current_draft.to_dict(), ensure_ascii=False)}"
        )
    ctx_blocks.append(f"[USER_MESSAGE]: {user_prompt}")

    current_parts: list[dict[str, Any]] = []
    if image_path:
        b64_data, mime_type = prepare_image_payload(image_path)
        if b64_data:
            current_parts.append({"inline_data": {"mime_type": mime_type, "data": b64_data}})
    if audio_payload and audio_payload[0] and audio_payload[1]:
        current_parts.append({"inline_data": {"mime_type": audio_payload[1], "data": audio_payload[0]}})
    current_parts.append({"text": "\n\n".join(ctx_blocks)})
    contents.append({"role": "user", "parts": current_parts})

    payload = {
        "contents": contents,
        "system_instruction": {"parts": [{"text": STRUCTURED_CHEF_SYSTEM_PROMPT}]},
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
            "responseSchema": CHEF_RESPONSE_JSON_SCHEMA,
        },
    }

    req_timeout = 50 if audio_payload else 30
    ok, raw_or_err = post_gemini_generate_content(api_key, payload, candidate_models=candidate_models, timeout=req_timeout)
    if not ok:
        return False, raw_or_err
    parsed = _extract_json_object(raw_or_err)
    if parsed is not None:
        return True, parsed
    return False, "Răspuns JSON invalid de la Gemini."


def call_openai_structured(
    api_key: str,
    history_messages: list[dict[str, Any]],
    user_prompt: str,
    current_draft: RecipeDraftV2 | None = None,
    user_preferences: dict[str, Any] | None = None,
    image_path: str | None = None,
    catalog_grounding: str = "",
    extra_context: str = "",
    model: str = "gpt-4o-mini",
) -> tuple[bool, dict[str, Any] | str]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": STRUCTURED_CHEF_SYSTEM_PROMPT}]
    for msg in history_messages[-10:]:
        role = "assistant" if msg.get("role") == "assistant" else "user"
        txt = str(msg.get("text", "")).strip()
        if txt:
            messages.append({"role": role, "content": txt})

    ctx_blocks = []
    user_ctx = _format_user_context(user_preferences)
    if user_ctx:
        ctx_blocks.append(user_ctx)
    if catalog_grounding:
        ctx_blocks.append(catalog_grounding)
    if extra_context:
        ctx_blocks.append(extra_context)
    if current_draft:
        ctx_blocks.append(
            f"[CURRENT_RECIPE_DRAFT_JSON]:\n{json.dumps(current_draft.to_dict(), ensure_ascii=False)}"
        )
    ctx_blocks.append(f"[USER_MESSAGE]: {user_prompt}")

    user_content: list[dict[str, Any]] = []
    if image_path:
        b64_data, mime_type = prepare_image_payload(image_path)
        if b64_data:
            user_content.append({"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}})
    user_content.append({"type": "text", "text": "\n\n".join(ctx_blocks)})
    messages.append({"role": "user", "content": user_content})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": 2048,
        "response_format": {"type": "json_object"},
    }
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            json=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            timeout=30,
        )
        if response.status_code != 200:
            return False, f"Eroare OpenAI ({response.status_code})"
        raw = response.json()["choices"][0]["message"]["content"]
        parsed = _extract_json_object(raw)
        return (True, parsed) if parsed is not None else (False, "JSON invalid OpenAI")
    except Exception as e:
        return False, f"Eroare OpenAI: {e}"


# ==============================================================================
# 2B. EXTERNAL LINK EXTRACTOR (TIKTOK / INSTAGRAM / YOUTUBE / RECIPE BLOGS)
# ==============================================================================

_SOCIAL_VIDEO_DOMAINS = (
    "tiktok.com",
    "instagram.com",
    "instagr.am",
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "fb.watch",
)

_AUDIO_MIME_BY_EXT = {
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
}


def _classify_link_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "tiktok.com" in host:
        return "tiktok"
    if "instagram.com" in host or "instagr.am" in host:
        return "instagram"
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    if "facebook.com" in host or "fb.watch" in host:
        return "facebook"
    return "web"


def _parse_subtitle_text(raw_sub: str) -> str:
    lines: list[str] = []
    seen_last = ""
    ts_pat = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?[\.,]\d{3}\s*-->")
    for raw in (raw_sub or "").splitlines():
        line = re.sub(r"<[^>]+>", "", raw).strip()
        if not line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or line.isdigit() or ts_pat.match(line):
            continue
        if line == seen_last:
            continue
        lines.append(line)
        seen_last = line
    return " ".join(strip_urls_and_promo_lines("\n".join(lines)).splitlines())


def _text_has_recipe_substance(description: str, transcript: str) -> bool:
    combined = f"{description}\n{transcript}".lower()
    if len(combined.strip()) < 160:
        return False
    has_qty = bool(re.search(r"\b\d+\s*(?:g|gr|kg|ml|l|buc|lingur|cup|tbsp|tsp|oz|min|°c|grade)\b", combined))
    has_steps = bool(
        re.search(
            r"\b(ingrediente|ingredients|mod de preparare|amestec|coace|fierbe|prăj|praj|căle|cale|mix|bake|cook|boil|fry)\b",
            combined,
        )
    )
    return has_qty and has_steps


def _find_recipe_jsonld(node: Any) -> dict[str, Any] | None:
    if isinstance(node, dict):
        t = node.get("@type")
        if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
            return node
        for val in node.values():
            found = _find_recipe_jsonld(val)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_recipe_jsonld(item)
            if found:
                return found
    return None


def _flatten_jsonld_instructions(raw_instr: Any) -> list[str]:
    steps: list[str] = []
    if isinstance(raw_instr, str):
        steps.extend([ln.strip() for ln in raw_instr.splitlines() if ln.strip()])
    elif isinstance(raw_instr, list):
        for item in raw_instr:
            if isinstance(item, str) and item.strip():
                steps.append(item.strip())
            elif isinstance(item, dict):
                if item.get("text"):
                    steps.append(str(item["text"]).strip())
                elif item.get("itemListElement"):
                    steps.extend(_flatten_jsonld_instructions(item["itemListElement"]))
    return steps


def _extract_web_recipe_page(url: str, platform: str = "web") -> dict[str, Any]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ro-RO,ro;q=0.9,en;q=0.8",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return {"ok": False, "platform": platform, "error": f"Pagina a răspuns cu cod {resp.status_code}."}
    except Exception as exc:
        return {"ok": False, "platform": platform, "error": f"Nu s-a putut accesa link-ul: {exc}"}

    soup = BeautifulSoup(resp.text, "html.parser")

    # 1. Structured schema.org Recipe JSON-LD
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_json = script.string or script.get_text() or ""
        try:
            data = json.loads(raw_json)
        except Exception:
            continue
        recipe_obj = _find_recipe_jsonld(data)
        if recipe_obj:
            title = str(recipe_obj.get("name") or "").strip()
            ing_list = recipe_obj.get("recipeIngredient") or []
            if isinstance(ing_list, str):
                ing_list = [ing_list]
            steps_list = _flatten_jsonld_instructions(recipe_obj.get("recipeInstructions"))
            parts = []
            if title:
                parts.append(f"Titlu: {title}")
            if recipe_obj.get("recipeYield"):
                parts.append(f"Porții: {recipe_obj.get('recipeYield')}")
            if recipe_obj.get("prepTime") or recipe_obj.get("cookTime"):
                parts.append(f"Timpi: prep={recipe_obj.get('prepTime', '')}, cook={recipe_obj.get('cookTime', '')}")
            if ing_list:
                parts.append("Ingrediente:\n" + "\n".join(f"- {str(i).strip()}" for i in ing_list if str(i).strip()))
            if steps_list:
                parts.append("Mod de preparare:\n" + "\n".join(f"{idx}. {st}" for idx, st in enumerate(steps_list, 1)))
            clean_text = strip_urls_and_promo_lines("\n".join(parts))
            if clean_text:
                return {
                    "ok": True,
                    "platform": platform,
                    "title": title,
                    "extracted_text": clean_text[:8000],
                    "audio_payload": None,
                }

    # 2. OpenGraph meta fallback (helpful for Instagram/TikTok captions when video blocked)
    og_title = ""
    og_desc = ""
    t_meta = soup.find("meta", attrs={"property": "og:title"})
    d_meta = soup.find("meta", attrs={"property": "og:description"}) or soup.find("meta", attrs={"name": "description"})
    if t_meta and t_meta.get("content"):
        og_title = str(t_meta["content"]).strip()
    if d_meta and d_meta.get("content"):
        og_desc = str(d_meta["content"]).strip()

    if platform in ("instagram", "tiktok", "facebook"):
        blocked_hints = ("log in", "login", "create an account", "autentific", "sign up")
        if og_desc and len(og_desc) >= 40 and not any(h in og_desc.lower() for h in blocked_hints):
            return {
                "ok": True,
                "platform": platform,
                "title": og_title,
                "extracted_text": strip_urls_and_promo_lines(f"Titlu: {og_title}\nDescriere:\n{og_desc}")[:6000],
                "audio_payload": None,
            }
        return {
            "ok": False,
            "platform": platform,
            "error": (
                f"{platform.capitalize()} a blocat accesul automat la acest link (necesită autentificare). "
                "Copiază descrierea postării sau încarcă un screenshot/poză din clip și îți generez rețeta imediat!"
            ),
        }

    for tag in soup(["script", "style", "iframe", "video", "audio", "noscript", "nav", "footer", "header"]):
        tag.decompose()
    h1 = soup.find("h1") or soup.find("title")
    title = h1.get_text(" ", strip=True) if h1 else og_title
    paragraphs = [p.get_text(" ", strip=True) for p in soup.find_all(["p", "li"]) if p.get_text(strip=True)]
    body = strip_urls_and_promo_lines("\n".join(paragraphs))
    if not body:
        return {"ok": False, "platform": platform, "error": "Nu am găsit text de rețetă pe această pagină."}
    return {
        "ok": True,
        "platform": platform,
        "title": title,
        "extracted_text": f"Titlu: {title}\n\n{body}"[:8000],
        "audio_payload": None,
    }


def extract_recipe_source_from_url(url: str, max_audio_bytes: int = 15 * 1024 * 1024) -> dict[str, Any]:
    """
    Extract recipe content from a public URL (TikTok, Instagram, YouTube, or recipe blog).
    Never persists video/audio files: any temporary audio needed for spoken recipes is deleted immediately.
    """
    ok_url, safe_or_err = is_safe_public_recipe_url(url)
    if not ok_url:
        return {"ok": False, "platform": "blocked", "error": safe_or_err}

    clean_url = safe_or_err
    platform = _classify_link_platform(clean_url)

    if platform == "web":
        return _extract_web_recipe_page(clean_url, platform="web")

    # Social video pipeline via yt-dlp (metadata + captions + subtitles + optional temp audio-only)
    try:
        import yt_dlp  # type: ignore
    except Exception:
        return _extract_web_recipe_page(clean_url, platform=platform)

    title = ""
    description = ""
    transcript = ""
    duration = None
    audio_payload: tuple[str, str] | None = None
    ytdlp_error = ""

    with tempfile.TemporaryDirectory() as tmpdir:
        meta_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["ro", "en"],
            "subtitlesformat": "vtt/srt/best",
            "noplaylist": True,
            "socket_timeout": 15,
            "outtmpl": os.path.join(tmpdir, "clip.%(ext)s"),
        }
        try:
            with yt_dlp.YoutubeDL(meta_opts) as ydl:
                info = ydl.extract_info(clean_url, download=True) or {}
            title = str(info.get("title") or "").strip()
            description = strip_urls_and_promo_lines(str(info.get("description") or ""))
            duration = info.get("duration")

            sub_files = sorted(glob.glob(os.path.join(tmpdir, "*.vtt")) + glob.glob(os.path.join(tmpdir, "*.srt")))
            if sub_files:
                with open(sub_files[0], "r", encoding="utf-8", errors="ignore") as sf:
                    transcript = _parse_subtitle_text(sf.read())
        except Exception as exc:
            ytdlp_error = str(exc)

        # If caption + subtitles don't contain full recipe text (common on TikTok/Reels), grab temp audio for Gemini
        if (not ytdlp_error) and (not _text_has_recipe_substance(description, transcript)):
            if duration is None or float(duration) <= 300:
                audio_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "noplaylist": True,
                    "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/worst",
                    "max_filesize": max_audio_bytes,
                    "socket_timeout": 20,
                    "outtmpl": os.path.join(tmpdir, "audio.%(ext)s"),
                }
                try:
                    with yt_dlp.YoutubeDL(audio_opts) as ydl:
                        ydl.download([clean_url])
                    audio_candidates = [
                        p
                        for p in sorted(glob.glob(os.path.join(tmpdir, "audio.*")))
                        if os.path.splitext(p)[1].lower() in _AUDIO_MIME_BY_EXT
                    ]
                    if audio_candidates:
                        audio_path = audio_candidates[0]
                        if os.path.getsize(audio_path) <= max_audio_bytes:
                            ext = os.path.splitext(audio_path)[1].lower()
                            with open(audio_path, "rb") as af:
                                b64_audio = base64.b64encode(af.read()).decode("utf-8")
                            audio_payload = (b64_audio, _AUDIO_MIME_BY_EXT[ext])
                except Exception:
                    pass

    text_blocks: list[str] = []
    if title:
        text_blocks.append(f"Titlu clip ({platform}): {title}")
    if description:
        text_blocks.append(f"Descriere / Caption:\n{description[:3500]}")
    if transcript:
        text_blocks.append(f"Subtitrări / Transcriere:\n{transcript[:6000]}")
    if audio_payload:
        text_blocks.append("Notă: Pista audio a clipului este atașată — ascultă ingredientele, cantitățile, temperaturile și pașii din audio.")

    if text_blocks or audio_payload:
        return {
            "ok": True,
            "platform": platform,
            "title": title,
            "extracted_text": "\n\n".join(text_blocks),
            "audio_payload": audio_payload,
        }

    # If yt-dlp failed (often Instagram login wall), try lightweight OG metadata fallback
    og_fallback = _extract_web_recipe_page(clean_url, platform=platform)
    if og_fallback.get("ok"):
        return og_fallback

    return {
        "ok": False,
        "platform": platform,
        "error": (
            f"Nu am putut extrage automat conținutul de pe {platform.capitalize()} "
            "(platforma cere uneori autentificare sau blochează accesul automat). "
            "Poți da copy-paste la descrierea postării sau poți încărca o poză/screenshot și îți construiesc rețeta imediat!"
        ),
    }


# ==============================================================================
# 3. APPLIANCE ADAPTATION RULES
# ==============================================================================

APPLIANCE_CONVERSION_RULES: dict[str, Any] = {
    "Airfryer": {
        "from_cuptor": {
            "temp_delta": -20,
            "time_factor": 0.75,
            "tips": [
                "Preîncălzește Airfryer-ul timp de 3 minute.",
                "Nu supraaglomera coșul pentru a permite aerului fierbinte să circule.",
                "Scutură coșul sau întoarce ingredientele la jumătatea timpului de gătire.",
            ],
        },
        "from_default": {
            "default_temp": 180,
            "time_factor": 0.8,
            "tips": [
                "Preîncălzește 3 minute la 180°C.",
                "Circulația aerului usucă rapid suprafața, obții o crustă crocantă fără mult ulei.",
                "Verifică mâncarea cu 3-4 minute înainte de expirarea timpului.",
            ],
        },
    },
    "Cuptor clasic": {
        "from_airfryer": {
            "temp_delta": +20,
            "time_factor": 1.25,
            "tips": [
                "Preîncălzește cuptorul 10-15 minute înainte de a introduce tava.",
                "Folosește hârtie de copt pe tavă pentru a preveni lipirea.",
                "Dacă folosești funcția de ventilație, scade temperatura cu 10-15°C.",
            ],
        },
        "from_default": {
            "default_temp": 190,
            "time_factor": 1.0,
            "tips": [
                "Preîncălzește cuptorul la temperatura indicată.",
                "Așază tava pe grătarul din mijloc pentru coacere uniformă.",
            ],
        },
    },
    "Plită (Gaz / Inducție)": {
        "from_default": {
            "default_temp": "Foc Mediu",
            "time_factor": 1.0,
            "tips": [
                "Încinge tigaia bine înainte de a adăuga uleiul sau ingredientele.",
                "Redu focul la mic-mediu odată ce preparatul a început să sfârâie uniform.",
                "Folosește un capac dacă dorești să păstrezi carnea suculentă.",
            ],
        }
    },
    "Cuptor cu microunde": {
        "from_default": {
            "default_temp": "750W - 800W",
            "time_factor": 0.4,
            "tips": [
                "Folosește un capac special ventilat pentru microunde pentru a păstra hidratarea.",
                "Amestecă preparatul la fiecare 2-3 minute pentru o încălzire omogenă.",
                "Lasă preparatul să stea 1 minut după oprirea microundelor pentru distribuirea căldurii.",
            ],
        }
    },
    "Multicooker / Instant Pot": {
        "from_default": {
            "default_temp": "Sauté / Pressure Cook High",
            "time_factor": 0.6,
            "tips": [
                "Folosește funcția 'Sauté' pentru a rumeni carnea și legumele la început.",
                "Asigură-te că adaugi minimum 150ml de lichid (apă/supă) pentru a crea abur.",
                "Eliberează presiunea treptat (Natural Release 5-10 min) pentru o carne fragedă.",
            ],
        }
    },
    "Grill electric / Sandwich Maker": {
        "from_default": {
            "default_temp": "200°C (Treapta Maximă)",
            "time_factor": 0.7,
            "tips": [
                "Încinge bine plăcile de grill până se stinge ledul martor.",
                "Unge plăcile cu o peliculă foarte subțire de ulei folosind o pensulă.",
                "Nu presa excesiv capacul pentru a nu scoate sucurile din preparat.",
            ],
        }
    },
}


THERMAL_STEP_KEYWORDS: tuple[str, ...] = (
    "coace", "coaceți", "preîncălzește", "preincalzeste", "rumenește", "rumeneste",
    "prăjește", "prajeste", "călește", "caleste", "fierbe", "clocot", "gătește",
    "gateste", "încălzește", "incalzeste", "încinge", "incinge", "frige",
    "gratinează", "gratineaza", "înăbușă", "inabusa", "airfry", "micround",
    "multicooker", "cuptor", "grill", "foc mic", "foc mediu", "foc mare", "foc iute",
    "°c", "grade", "watt", "presiune",
)

PREP_ONLY_KEYWORDS: tuple[str, ...] = (
    "toacă", "toaca", "taie", "mărunțește", "marunteste", "curăță", "curata",
    "spală", "spala", "rade", "amestecă", "amesteca", "bate", "frământă",
    "framanta", "dospit", "dospește", "frigider", "răcește", "raceste",
    "marinează", "marineaza", "odihnește", "odihneste", "ornează", "presară",
)


def is_thermal_step(step_text: str) -> bool:
    """Return True when a recipe step applies heat/cooking, False for cold prep (chopping, mixing, marinating)."""
    low = (step_text or "").strip().lower()
    if not low:
        return False
    if extract_temperature_c_from_text(low) is not None or re.search(r"\b\d{3,4}\s*w\b", low):
        return True
    if any(kw in low for kw in THERMAL_STEP_KEYWORDS):
        return True
    if any(kw in low for kw in PREP_ONLY_KEYWORDS):
        return False
    return False


_GROUNDING_STOPWORDS = {
    "vreau", "reteta", "rețetă", "rețeta", "retete", "pentru", "adapteaza", "adaptează",
    "portii", "porții", "persoane", "cuptor", "airfryer", "plita", "plită", "multicooker",
    "microunde", "grill", "rapid", "rapida", "rapidă", "buna", "bună", "fara", "fără",
    "schimba", "schimbă", "inlocuieste", "înlocuiește", "cum", "fac", "faci", "am",
    "din", "sau", "mai", "picant", "picanta", "picantă", "calorii", "timp", "minute",
}


def fetch_catalog_grounding(
    user_text: str,
    current_draft: RecipeDraftV2 | None = None,
    limit: int = 3,
    db_path: str | None = None,
) -> str:
    """Retrieve compact validated reference recipes from the curated local DB to anchor Gemini outputs."""
    tokens = re.findall(r"[a-zăâîșț]{3,}", (user_text or "").lower())
    if current_draft and current_draft.title:
        tokens.extend(re.findall(r"[a-zăâîșț]{3,}", current_draft.title.lower()))
    keywords = [t for t in dict.fromkeys(tokens) if t not in _GROUNDING_STOPWORDS][:4]
    if not keywords:
        return ""

    matches_by_id: dict[int, dict[str, Any]] = {}
    for kw in keywords[:2]:
        try:
            rows = search_recipes(None, ingredient_query=kw, filter_mode="community", db_path=db_path)
        except Exception:
            rows = []
        for r in rows[:8]:
            rid = int(r["id"])
            if rid not in matches_by_id:
                matches_by_id[rid] = r

    if not matches_by_id:
        return ""

    ordered = sorted(
        matches_by_id.values(),
        key=lambda r: (1 if r.get("author_type") == "system_curated" else 0, len(r.get("structured_steps") or [])),
        reverse=True,
    )[:limit]

    lines = ["[REFERINȚE CATALOG INTERN VALIDATE (folosește temperaturi/timpi/proporții reale similare)]:"]
    for rec in ordered:
        temps = [
            f"{st['temperature_c']}°C"
            for st in (rec.get("structured_steps") or [])
            if isinstance(st, dict) and st.get("temperature_c")
        ]
        temp_info = f", Temp pași: {', '.join(dict.fromkeys(temps))}" if temps else ""
        ing_preview = ", ".join(
            f"{i.get('quantity') or ''} {i.get('unit') or ''} {i.get('name', '')}".strip()
            for i in (rec.get("structured_ingredients") or [])[:5]
            if isinstance(i, dict)
        )
        lines.append(
            f"- {rec['title']} | Aparat: {rec.get('appliance', 'Plită')} | "
            f"Prep: {rec.get('prep_time', 0)}m, Gătire: {rec.get('cook_time_min', 0)}m{temp_info} | "
            f"Ingrediente cheie: {ing_preview}"
        )
    return "\n".join(lines)


def verify_culinary_accuracy(
    prev_draft: RecipeDraftV2 | None,
    draft: RecipeDraftV2,
    user_text: str = "",
) -> tuple[RecipeDraftV2, list[str]]:
    """
    Deterministic post-LLM verifier enforcing physical appliance bounds, scaling calorie invariance,
    microwave metal safety, and step-vs-cook_time consistency.
    """
    warnings: list[str] = []
    app_low = (draft.appliance or "").lower()

    # 1. Preserve calories_per_serving when user purely scaled servings
    if (
        prev_draft is not None
        and prev_draft.servings > 0
        and draft.servings != prev_draft.servings
        and prev_draft.calories_per_serving > 0
    ):
        ratio = draft.servings / prev_draft.servings
        expected_if_buggy = prev_draft.calories_per_serving * ratio
        if (
            abs(ratio - 1.0) >= 0.25
            and len(draft.ingredients) == len(prev_draft.ingredients)
            and abs(draft.calories_per_serving - expected_if_buggy) <= expected_if_buggy * 0.15
        ):
            draft.calories_per_serving = prev_draft.calories_per_serving

    # 2. Enforce physical appliance temperature limits & safety rules
    thermal_sec_sum = 0
    for st in draft.steps:
        inst_low = st.instruction.lower()
        if st.temperature_c is None:
            st.temperature_c = extract_temperature_c_from_text(st.instruction)
        if st.duration_sec is None:
            st.duration_sec = extract_duration_seconds_from_text(st.instruction)

        if "airfryer" in app_low and st.temperature_c is not None:
            if st.temperature_c > 230:
                warnings.append(
                    f"Pasul {st.step_number}: temperatura {st.temperature_c}°C depășește limita Airfryer; ajustată la 205°C."
                )
                st.temperature_c = 205
            elif st.temperature_c < 60:
                st.temperature_c = 80

        if "microunde" in app_low:
            if any(m in inst_low for m in ("folie de aluminiu", "tavă metalică", "tava metalica", "cratiță metalică")):
                warnings.append("Siguranță Microunde: nu introduce folie de aluminiu sau vase metalice!")
            if st.temperature_c is not None and st.temperature_c >= 120 and "convecție" not in inst_low:
                warnings.append(
                    f"Pasul {st.step_number}: microundele standard nu gătesc la {st.temperature_c}°C; setează puterea în Wați (ex: 750W-800W)."
                )
                st.temperature_c = None

        if "cuptor" in app_low and "microunde" not in app_low and st.temperature_c is not None and st.temperature_c > 260:
            warnings.append(
                f"Pasul {st.step_number}: temperatura {st.temperature_c}°C depășește cuptorul casnic; ajustată la 250°C."
            )
            st.temperature_c = 250

        if is_thermal_step(st.instruction) and st.duration_sec:
            thermal_sec_sum += int(st.duration_sec)

    # 3. Sync cook_time_min with explicit thermal step durations when missing or severely underestimated
    if thermal_sec_sum > 0:
        thermal_min = max(1, int(round(thermal_sec_sum / 60)))
        if draft.cook_time_min <= 0 or draft.cook_time_min + 10 < thermal_min:
            draft.cook_time_min = thermal_min

    # 4. Flag physically incompatible liquid/grill combinations
    title_ing_low = (draft.title + " " + " ".join(i.name for i in draft.ingredients)).lower()
    if "grill" in app_low and any(liq in title_ing_low for liq in ("ciorbă", "ciorba", "supă", "supa")):
        warnings.append("Grill-ul electric nu este potrivit pentru ciorbe/supe lichide; folosește Plită sau Multicooker.")

    return draft, list(dict.fromkeys(warnings))


def extract_recipe_temperature(instructions_text: str) -> int | None:
    match = re.search(r"(\d{2,3})\s*(?:°\s*C|grade\b|celsius\b)", instructions_text, re.IGNORECASE)
    return int(match.group(1)) if match else None


COOKING_ADAPT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "adapted_temperature": {"type": "STRING"},
        "adapted_time": {"type": "INTEGER"},
        "chef_tips": {"type": "ARRAY", "items": {"type": "STRING"}},
        "adapted_steps": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "step_number": {"type": "INTEGER"},
                    "adapted_instruction": {"type": "STRING"},
                    "adapted_duration_sec": {"type": "INTEGER"},
                    "is_thermal": {"type": "BOOLEAN"},
                },
                "required": ["step_number", "adapted_instruction", "adapted_duration_sec", "is_thermal"],
            },
        },
    },
    "required": ["adapted_temperature", "adapted_time", "chef_tips", "adapted_steps"],
}

_COOKING_ADAPT_CACHE: dict[tuple[str, str, str], dict[str, Any]] = {}


def adapt_recipe_with_gemini(
    recipe: dict[str, Any],
    target_appliance: str,
    user_model: str = "",
) -> dict[str, Any]:
    """
    Adapt recipe steps, temperatures, and per-step timers for the user's exact appliance + model ID using Gemini.
    Caches results in memory per (recipe_title_or_id, target_appliance, user_model) and falls back cleanly on error.
    """
    recipe_key = str(recipe.get("id") or recipe.get("title") or "recipe")
    clean_model = (user_model or "").strip()
    cache_key = (recipe_key, target_appliance, clean_model)
    if cache_key in _COOKING_ADAPT_CACHE:
        return copy.deepcopy(_COOKING_ADAPT_CACHE[cache_key])

    fallback_res = adapt_recipe_for_appliance(recipe, target_appliance)
    fallback_res["user_model"] = clean_model
    fallback_res["used_gemini"] = False
    fallback_res["adapted_steps"] = []

    api_key, provider = get_configured_api_key()
    if not api_key or provider != "gemini":
        return fallback_res

    instructions_text = str(recipe.get("instructions") or "").strip()
    orig_app = str(recipe.get("appliance") or "Plită")
    orig_time = int(recipe.get("prep_time") or recipe.get("cook_time_min") or 25)
    model_note = f" (Model exact utilizator: {clean_model})" if clean_model else ""

    prompt = (
        f"REȚETĂ: {recipe.get('title', 'Rețetă')}\n"
        f"APARAT ORIGINAL: {orig_app} | TIMP ORIGINAL: {orig_time} min\n"
        f"APARAT ȚINTĂ: {target_appliance}{model_note}\n"
        f"INGREDIENTE: {recipe.get('ingredients', '')}\n"
        f"PAȘI ORIGINALI:\n{instructions_text}\n\n"
        "INSTRUCȚIUNI STRICTE:\n"
        "1. Folosește specificațiile tehnice reale ale modelului indicat (putere W, capacitate coș, convecție, presiune) dacă este specificat.\n"
        "2. Păstrează `is_thermal = false` și durata originală neschimbată pentru pașii de pregătire la rece (tocat, amestecat, marinat).\n"
        "3. Adaptează temperaturile (°C sau Wați) și duratele în secunde (`adapted_duration_sec`) DOAR pentru pașii termici.\n"
        "4. Returnează `adapted_steps` în aceeași ordine cu pașii originali și 2-3 `chef_tips` concrete pentru modelul utilizatorului."
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "system_instruction": {"parts": [{"text": CULINARY_SYSTEM_PROMPT}]},
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "responseSchema": COOKING_ADAPT_SCHEMA,
        },
    }
    ok, raw_or_err = post_gemini_generate_content(api_key, payload, candidate_models=DEFAULT_GEMINI_MODELS, timeout=25)
    if not ok:
        fallback_res["error_detail"] = raw_or_err
        return fallback_res

    parsed = _extract_json_object(raw_or_err)
    if not parsed or not isinstance(parsed.get("adapted_steps"), list):
        fallback_res["error_detail"] = "Răspuns JSON invalid la adaptarea aparatului."
        return fallback_res

    # Enforce prep-step safety even on LLM step outputs
    orig_lines = [re.sub(r"^\d+[\.\)]\s*", "", ln.strip()) for ln in instructions_text.splitlines() if ln.strip()]
    normalized_steps: list[dict[str, Any]] = []
    for idx, st in enumerate(parsed["adapted_steps"]):
        if not isinstance(st, dict):
            continue
        orig_line = orig_lines[idx] if idx < len(orig_lines) else ""
        thermal = bool(st.get("is_thermal")) and (is_thermal_step(orig_line) if orig_line else True)
        orig_sec = extract_duration_seconds_from_text(orig_line) if orig_line else None
        try:
            dur_sec = max(0, int(st.get("adapted_duration_sec") or 0))
        except (TypeError, ValueError):
            dur_sec = 0
        if not thermal and orig_sec is not None:
            dur_sec = orig_sec
        normalized_steps.append(
            {
                "step_number": int(st.get("step_number") or (idx + 1)),
                "adapted_instruction": str(st.get("adapted_instruction") or orig_line).strip(),
                "adapted_duration_sec": dur_sec,
                "is_thermal": thermal,
            }
        )

    try:
        ad_time = max(1, int(parsed.get("adapted_time") or fallback_res["adapted_time"]))
    except (TypeError, ValueError):
        ad_time = fallback_res["adapted_time"]

    result = {
        "original_appliance": orig_app,
        "target_appliance": target_appliance,
        "user_model": clean_model,
        "original_time": orig_time,
        "adapted_time": ad_time,
        "adapted_temperature": str(parsed.get("adapted_temperature") or fallback_res["adapted_temperature"]),
        "chef_tips": [str(t).strip() for t in (parsed.get("chef_tips") or []) if str(t).strip()] or fallback_res["chef_tips"],
        "time_factor": fallback_res["time_factor"],
        "adapted_steps": normalized_steps,
        "used_gemini": True,
    }
    _COOKING_ADAPT_CACHE[cache_key] = copy.deepcopy(result)
    return result


def adapt_recipe_for_appliance(recipe: dict[str, Any], target_appliance: str) -> dict[str, Any]:
    orig_appliance = recipe.get("appliance") or "Plită"
    orig_time = recipe.get("prep_time") or 25
    instructions = recipe.get("instructions", "")
    orig_temp = extract_recipe_temperature(instructions)

    rule_book = APPLIANCE_CONVERSION_RULES.get(target_appliance, {})
    conv_key = "from_default"
    if "cuptor" in orig_appliance.lower() and target_appliance == "Airfryer":
        conv_key = "from_cuptor"
    elif "airfryer" in orig_appliance.lower() and "cuptor" in target_appliance.lower():
        conv_key = "from_airfryer"

    rule = rule_book.get(conv_key, rule_book.get("from_default", {}))

    if orig_temp:
        adapted_temp_str = f"{orig_temp + rule.get('temp_delta', 0)}°C"
    elif "default_temp" in rule:
        d_temp = rule["default_temp"]
        adapted_temp_str = f"{d_temp}°C" if isinstance(d_temp, int) else str(d_temp)
    else:
        adapted_temp_str = "Conform aparatului"

    time_factor = rule.get("time_factor", 1.0)
    adapted_time = max(5, int(round(orig_time * time_factor)))
    tips = copy.deepcopy(
        rule.get(
            "tips",
            [
                f"Urmărește gătirea cu atenție în {target_appliance}.",
                "Ajustează temperatura în funcție de grosimea alimentelor.",
            ],
        )
    )
    return {
        "original_appliance": orig_appliance,
        "target_appliance": target_appliance,
        "original_time": orig_time,
        "adapted_time": adapted_time,
        "adapted_temperature": adapted_temp_str,
        "chef_tips": tips,
        "time_factor": time_factor,
    }


# ==============================================================================
# 4. DETERMINISTIC OFFLINE CHAT-TO-RECIPE ENGINE
# ==============================================================================


def _scale_draft_servings(draft: RecipeDraftV2, target_servings: int) -> RecipeDraftV2:
    scaled = RecipeDraftV2.from_dict(draft.to_dict())
    old_servings = max(1, scaled.servings)
    factor = target_servings / old_servings
    scaled.servings = target_servings
    for ing in scaled.ingredients:
        if ing.quantity is not None:
            new_q = ing.quantity * factor
            ing.quantity = round(new_q, 1) if not float(new_q).is_integer() else float(int(new_q))
    return scaled


def _build_offline_recipe_from_prompt(clean: str, original_prompt: str) -> RecipeDraftV2 | None:
    if any(w in clean for w in ["omleta", "omletă", "ou", "oua", "ouă"]):
        return RecipeDraftV2(
            title="Omletă pufoasă cu ierburi și brânză",
            summary="Mic dejun rapid și proteic, gata în 10 minute.",
            servings=2,
            prep_time_min=4,
            cook_time_min=6,
            calories_per_serving=320,
            appliance="Plită",
            ingredients=[
                IngredientItem("ouă", 4, "buc"),
                IngredientItem("telemea sau cașcaval ras", 60, "g"),
                IngredientItem("unt", 15, "g"),
                IngredientItem("pătrunjel proaspăt", 1, "lingură", "tocat"),
                IngredientItem("sare și piper", None, "după gust"),
            ],
            steps=[
                RecipeStep(1, "Bate ouăle energic timp de 30 secunde cu un praf de sare și piper.", duration_sec=30),
                RecipeStep(2, "Încinge tigaia la foc mediu și topește untul.", duration_sec=60),
                RecipeStep(3, "Toarnă ouăle și gătește 3 minute, presară brânza și pătrunjelul, apoi pliază.", duration_sec=180),
            ],
            tags=["rapid", "mic-dejun", "high-protein"],
        )

    if any(w in clean for w in ["pui", "piept de pui", "curcan"]):
        use_airfryer = "airfryer" in clean
        return RecipeDraftV2(
            title="Fâșii fragede de pui cu usturoi și boia",
            summary="Piept de pui aromat, gătit rapid și suculent.",
            servings=2,
            prep_time_min=5,
            cook_time_min=15,
            calories_per_serving=390,
            appliance="Airfryer" if use_airfryer else "Plită",
            ingredients=[
                IngredientItem("piept de pui", 400, "g", "tăiat fâșii"),
                IngredientItem("ulei de măsline", 1, "lingură"),
                IngredientItem("boia dulce", 1, "linguriță"),
                IngredientItem("usturoi granulat", 1, "linguriță"),
                IngredientItem("sare și piper", None, "după gust"),
            ],
            steps=[
                RecipeStep(1, "Amestecă fâșiile de pui cu uleiul de măsline, boiaua, usturoiul, sarea și piperul.", duration_sec=300),
                RecipeStep(
                    2,
                    "Gătește la Airfryer la 180°C timp de 14 minute, scuturând coșul la jumătate."
                    if use_airfryer
                    else "Rumenește puiul în tigaie la foc mediu 10-12 minute până devine auriu.",
                    duration_sec=840 if use_airfryer else 720,
                    temperature_c=180 if use_airfryer else None,
                ),
            ],
            tags=["high-protein", "rapid", "cina"],
        )

    if any(w in clean for w in ["paste", "spaghete", "penne"]):
        return RecipeDraftV2(
            title="Paste cremoase cu usturoi și roșii cherry",
            summary="Paste rapide cu sos ușor aromatizat.",
            servings=2,
            prep_time_min=5,
            cook_time_min=12,
            calories_per_serving=450,
            appliance="Plită",
            ingredients=[
                IngredientItem("paste penne sau spaghete", 200, "g"),
                IngredientItem("roșii cherry", 200, "g", "tăiate jumătăți"),
                IngredientItem("usturoi", 3, "căței", "feliat subțire"),
                IngredientItem("ulei de măsline", 2, "lingură"),
                IngredientItem("parmezan ras", 40, "g"),
            ],
            steps=[
                RecipeStep(1, "Fierbe pastele în apă cu sare timp de 10 minute până devin al dente.", duration_sec=600),
                RecipeStep(2, "Călește usturoiul în ulei de măsline 1 minut, apoi adaugă roșiile cherry 4 minute.", duration_sec=300),
                RecipeStep(3, "Amestecă pastele scurse în tigaie cu 50 ml apă de la paste și parmezanul ras.", duration_sec=120),
            ],
            tags=["paste", "rapid", "vegetarian"],
            dietary_flags=["vegetarian"],
        )

    list_match = re.search(r"(?:am|cu|folosind|din)\s+(.+)$", original_prompt, re.IGNORECASE)
    if list_match and ("," in list_match.group(1) or " și " in list_match.group(1).lower() or " si " in list_match.group(1).lower()):
        raw_items = re.split(r",|\s+și\s+|\s+si\s+", list_match.group(1))
        parsed_ings = [parse_ingredient_line(p.strip(" .!?")) for p in raw_items if len(p.strip(" .!?")) >= 2]
        parsed_ings = [i for i in parsed_ings if i.name]
        if len(parsed_ings) >= 2:
            main_names = ", ".join(i.name for i in parsed_ings[:3])
            return RecipeDraftV2(
                title=f"Tigaie rapidă cu {main_names}",
                summary=f"Rețetă improvizată din ingredientele tale: {main_names}.",
                servings=2,
                prep_time_min=10,
                cook_time_min=15,
                calories_per_serving=380,
                appliance="Plită",
                ingredients=parsed_ings + [IngredientItem("ulei de măsline", 1, "lingură"), IngredientItem("sare și piper", None, "după gust")],
                steps=[
                    RecipeStep(1, f"Pregătește și taie uniform ingredientele principale ({main_names}).", duration_sec=300),
                    RecipeStep(2, "Încinge uleiul în tigaie la foc mediu și gătește ingredientele 12-15 minute până se rumenesc.", duration_sec=900),
                    RecipeStep(3, "Asezonează cu sare și piper după gust și servește cald.", duration_sec=60),
                ],
                tags=["improvizat", "rapid"],
            )
    return None


def deterministic_offline_turn(
    user_prompt: str,
    current_draft: RecipeDraftV2 | None = None,
    user_preferences: dict[str, Any] | None = None,
    image_path: str | None = None,
) -> dict[str, Any]:
    """Deterministic offline Chat-to-Recipe processor (works without an API key)."""
    clean = (user_prompt or "").strip().lower()
    open_questions: list[str] = []
    warnings: list[str] = []

    if image_path and not current_draft and len(clean) < 15:
        return {
            "intent": "clarify",
            "assistant_message": (
                "Am primit imaginea! În modul offline (fără cheie API configurată), "
                "scrie-mi 2-3 ingrediente pe care le vezi (ex: 'am ouă, roșii și brânză') și îți construiesc imediat rețeta structurată."
            ),
            "should_update_draft": False,
            "updated_recipe": None,
            "open_questions": ["Ce ingrediente principale ai în poză?"],
            "warnings": [],
        }

    if current_draft is not None:
        draft = RecipeDraftV2.from_dict(current_draft.to_dict())
        modified = False
        changes_desc: list[str] = []

        scale_match = re.search(r"(?:la|pentru|scale\s+to|make\s+it)\s+(\d{1,2})\s*(?:por[tț]ii|persoane|servings)?\b", clean)
        if scale_match:
            target_servings = max(1, min(50, int(scale_match.group(1))))
            if target_servings != draft.servings:
                draft = _scale_draft_servings(draft, target_servings)
                modified = True
                changes_desc.append(f"am scalat cantitățile la {target_servings} porții")
        elif any(w in clean for w in ["dublează", "dubleaza", "double"]):
            target_servings = min(50, draft.servings * 2)
            draft = _scale_draft_servings(draft, target_servings)
            modified = True
            changes_desc.append(f"am dublat rețeta la {target_servings} porții")

        swap_match = re.search(
            r"(?:schimb[aă]|înlocuie[sș]te|inlocuieste|swap)\s+(.+?)\s+(?:cu|for|with|în|in)\s+(.+?)(?:$|[.,!])",
            clean,
        )
        if swap_match:
            old_kw = swap_match.group(1).strip()
            new_kw = swap_match.group(2).strip()
            replaced = False
            for idx, ing in enumerate(draft.ingredients):
                if old_kw in ing.name.lower() or ing.name.lower() in old_kw:
                    draft.ingredients[idx] = IngredientItem(
                        name=new_kw,
                        quantity=ing.quantity,
                        unit=ing.unit,
                        notes=f"înlocuitor pentru {ing.name}",
                    )
                    replaced = True
            if not replaced:
                draft.ingredients.append(IngredientItem(name=new_kw, quantity=None, unit="după gust"))
            for st in draft.steps:
                if old_kw in st.instruction.lower():
                    st.instruction = re.sub(re.escape(old_kw), new_kw, st.instruction, flags=re.IGNORECASE)
            modified = True
            changes_desc.append(f"am înlocuit '{old_kw}' cu '{new_kw}'")

        if any(w in clean for w in ["picant", "picantă", "picanta", "iute", "spicier"]):
            if not any("chili" in i.name.lower() or "ardei iute" in i.name.lower() for i in draft.ingredients):
                draft.ingredients.append(IngredientItem("fulgi de chili", 0.5, "linguriță", "pentru gust picant"))
                draft.steps.append(RecipeStep(len(draft.steps) + 1, "Presară fulgii de chili spre final pentru o notă picantă.", duration_sec=30))
                if "picant" not in draft.tags:
                    draft.tags.append("picant")
                modified = True
                changes_desc.append("am adăugat fulgi de chili pentru un gust mai picant")

        appliance_map = {
            "airfryer": "Airfryer",
            "cuptor cu microunde": "Cuptor cu microunde",
            "microunde": "Cuptor cu microunde",
            "cuptor": "Cuptor clasic",
            "multicooker": "Multicooker / Instant Pot",
            "grill": "Grill electric / Sandwich Maker",
            "plita": "Plită (Gaz / Inducție)",
            "plită": "Plită (Gaz / Inducție)",
        }
        for kw, target_app in appliance_map.items():
            if kw in clean and target_app.lower() not in draft.appliance.lower():
                adapted = adapt_recipe_for_appliance(
                    {
                        "appliance": draft.appliance,
                        "prep_time": draft.total_time_min() or 20,
                        "instructions": draft.to_legacy_instructions(),
                    },
                    target_app,
                )
                draft.appliance = target_app
                draft.cook_time_min = adapted["adapted_time"]
                draft.steps.append(
                    RecipeStep(
                        len(draft.steps) + 1,
                        f"Adaptare {target_app}: gătește la {adapted['adapted_temperature']} aproximativ {adapted['adapted_time']} minute.",
                        duration_sec=adapted["adapted_time"] * 60,
                    )
                )
                modified = True
                changes_desc.append(f"am adaptat rețeta pentru {target_app} ({adapted['adapted_temperature']}, {adapted['adapted_time']} min)")
                break

        rem_match = re.search(r"(?:f[aă]r[aă]|scoate|elimin[aă])\s+([a-zăâîșț\s-]{2,30})(?:$|,|și|\.)", clean)
        if rem_match and not swap_match:
            target_rem = rem_match.group(1).strip()
            before_len = len(draft.ingredients)
            draft.ingredients = [i for i in draft.ingredients if target_rem not in i.name.lower()]
            if len(draft.ingredients) < before_len:
                modified = True
                changes_desc.append(f"am eliminat '{target_rem}'")

        if modified:
            return {
                "intent": "refine_draft",
                "assistant_message": f"Am actualizat rețeta „{draft.title}”: " + "; ".join(changes_desc) + ".",
                "should_update_draft": True,
                "updated_recipe": draft.to_dict(),
                "open_questions": open_questions,
                "warnings": warnings,
            }

    created = _build_offline_recipe_from_prompt(clean, user_prompt)
    if created is not None:
        missing_qty = [i.name for i in created.ingredients if i.quantity is None and i.unit != "după gust"]
        if missing_qty:
            open_questions.append(f"Ce cantități preferi pentru: {', '.join(missing_qty)}?")
        return {
            "intent": "create_draft",
            "assistant_message": (
                f"Am pregătit draft-ul structurat pentru **{created.title}** ({created.servings} porții, "
                f"{created.total_time_min()} min, {created.appliance}). "
                "Poți să îmi ceri în chat să schimb ingrediente, să scalez porțiile sau să adaptez aparatul!"
            ),
            "should_update_draft": True,
            "updated_recipe": created.to_dict(),
            "open_questions": open_questions,
            "warnings": warnings,
        }

    return {
        "intent": "brainstorm",
        "assistant_message": (
            "Spune-mi ce ai prin frigider sau ce poftă ai (ex: *'am pui, usturoi și roșii'*, "
            "*'vreau paste rapide'* sau *'o omletă proteică'*) și îți generez imediat o rețetă structurată în panoul din dreapta!"
        ),
        "should_update_draft": False,
        "updated_recipe": None,
        "open_questions": ["Ce ingrediente ai la îndemână sau ce timp de gătire preferi?"],
        "warnings": [],
    }


def generate_offline_culinary_response(
    prompt: str,
    image_path: str | None = None,
    user_preferences: dict[str, Any] | None = None,
) -> str:
    res = deterministic_offline_turn(prompt, current_draft=None, user_preferences=user_preferences, image_path=image_path)
    return res["assistant_message"]


def ask_chef_ai(
    prompt: str,
    image_path: str | None = None,
    user_preferences: dict[str, Any] | None = None,
) -> str:
    is_blocked, canned = check_local_guardrails(prompt)
    if is_blocked:
        return canned
    user_ctx = _format_user_context(user_preferences)
    full_prompt = f"{user_ctx}\n{prompt}" if user_ctx else prompt
    api_key, provider = get_configured_api_key()
    if not api_key:
        return generate_offline_culinary_response(prompt, image_path, user_preferences)
    if provider == "gemini":
        ok, res = call_gemini_api(api_key, full_prompt, image_path)
        if ok:
            return res
    elif provider == "openai":
        ok, res = call_openai_api(api_key, full_prompt, image_path)
        if ok:
            return res
    return generate_offline_culinary_response(prompt, image_path, user_preferences)


# ==============================================================================
# 5. RECIPE DIFFING & CHAT-TO-RECIPE STATE MACHINE
# ==============================================================================


def _format_ing_short(ing: IngredientItem) -> str:
    return ing.format_display()


def compute_recipe_diff(
    prev: RecipeDraftV2 | None,
    curr: RecipeDraftV2 | None,
) -> DraftDiff:
    """Compute a deterministic field-level diff between two RecipeDraftV2 objects."""
    diff = DraftDiff()
    if curr is None:
        return diff

    if prev is None:
        if curr.title:
            diff.metadata_changes["title"] = ("—", curr.title)
        diff.metadata_changes["servings"] = ("—", curr.servings)
        diff.metadata_changes["appliance"] = ("—", curr.appliance)
        diff.added_ingredients = [_format_ing_short(i) for i in curr.ingredients]
        diff.added_steps = [f"{s.step_number}. {s.instruction}" for s in curr.steps]
        diff.added_tags = list(curr.tags)
        return diff

    meta_fields = (
        "title",
        "summary",
        "servings",
        "prep_time_min",
        "cook_time_min",
        "calories_per_serving",
        "appliance",
    )
    for fld in meta_fields:
        old_v = getattr(prev, fld)
        new_v = getattr(curr, fld)
        if old_v != new_v:
            diff.metadata_changes[fld] = (old_v, new_v)

    prev_map = {(i.normalized_name or i.name.lower()): i for i in prev.ingredients if i.name}
    curr_map = {(i.normalized_name or i.name.lower()): i for i in curr.ingredients if i.name}

    for key, ing in curr_map.items():
        if key not in prev_map:
            diff.added_ingredients.append(_format_ing_short(ing))
        else:
            old_ing = prev_map[key]
            if (
                old_ing.quantity != ing.quantity
                or old_ing.unit != ing.unit
                or old_ing.notes != ing.notes
                or old_ing.name != ing.name
            ):
                diff.modified_ingredients.append((_format_ing_short(old_ing), _format_ing_short(ing)))

    for key, old_ing in prev_map.items():
        if key not in curr_map:
            diff.removed_ingredients.append(_format_ing_short(old_ing))

    max_steps = max(len(prev.steps), len(curr.steps))
    for idx in range(max_steps):
        if idx >= len(prev.steps):
            st = curr.steps[idx]
            diff.added_steps.append(f"{st.step_number}. {st.instruction}")
        elif idx >= len(curr.steps):
            st = prev.steps[idx]
            diff.removed_steps.append(f"{st.step_number}. {st.instruction}")
        else:
            old_st = prev.steps[idx]
            new_st = curr.steps[idx]
            if old_st.instruction != new_st.instruction:
                diff.modified_steps.append((new_st.step_number, old_st.instruction, new_st.instruction))

    prev_tags = set(prev.tags)
    curr_tags = set(curr.tags)
    diff.added_tags = sorted(curr_tags - prev_tags)
    diff.removed_tags = sorted(prev_tags - curr_tags)

    return diff


def _detect_profile_conflicts(
    draft: RecipeDraftV2 | None,
    user_preferences: dict[str, Any] | None,
) -> list[str]:
    if not draft or not user_preferences:
        return []
    warnings: list[str] = []
    ing_text = " ".join(i.name.lower() for i in draft.ingredients)

    for allergy in user_preferences.get("allergies", []) or []:
        key = str(allergy).strip().lower()
        keywords = ALLERGY_KEYWORDS.get(key, (key,))
        matched = [kw for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", ing_text)]
        if matched:
            warnings.append(f"Conflict alergie ({allergy}): rețeta conține {', '.join(matched)}.")

    disliked_raw = str(user_preferences.get("disliked_ingredients", "") or "")
    for item in [d.strip().lower() for d in disliked_raw.split(",") if d.strip()]:
        if re.search(rf"\b{re.escape(item)}\b", ing_text):
            warnings.append(f"Ingredient evitat din profil: '{item}'.")

    return warnings


def _detect_prompt_contradiction(user_text: str, draft: RecipeDraftV2 | None) -> list[str]:
    clean = (user_text or "").lower()
    notes: list[str] = []
    if ("fără lactate" in clean or "fara lactate" in clean or "vegan" in clean) and any(
        w in clean for w in ("parmezan", "unt", "smântână", "smantana", "brânză", "branza", "pui", "ouă", "oua")
    ):
        notes.append(
            "Ai cerut o restricție (ex: fără lactate/vegan) împreună cu un ingredient incompatibil în același mesaj."
        )
    return notes


class ChatToRecipeService:
    """Stateful Chat-to-Recipe pipeline coordinating conversation, extraction, validation, diffing, and saving."""

    def start_session(
        self,
        user_id: int,
        title: str | None = None,
        source_recipe_id: int | None = None,
        db_path: str | None = None,
    ) -> dict[str, Any]:
        initial_draft: RecipeDraftV2 | None = None
        session_title = title or "Rețetă nouă cu Chef AI"

        if source_recipe_id is not None:
            source = get_recipe_by_id(source_recipe_id, viewer_user_id=user_id, db_path=db_path)
            if not source:
                raise PermissionError("Rețeta sursă nu există sau nu este accesibilă.")
            initial_draft = RecipeDraftV2.from_legacy_recipe(source)
            if not initial_draft.title.endswith("(Remix)"):
                initial_draft.title = f"{initial_draft.title[:110]} (Remix)"
            initial_draft.visibility = "draft"
            initial_draft.forked_from_recipe_id = source_recipe_id
            initial_draft.source_credit = None
            initial_draft.author_type = "user"
            session_title = f"Remix: {source['title']}"

        sid = create_chat_session(
            user_id=user_id,
            title=session_title,
            source_recipe_id=source_recipe_id,
            initial_draft=initial_draft,
            state=ChatState.REFINING if initial_draft else ChatState.EMPTY,
            db_path=db_path,
        )
        if initial_draft:
            append_chat_message(
                sid,
                user_id,
                "assistant",
                f"Am încărcat rețeta „{initial_draft.title}” în editorul live. "
                "Spune-mi cum vrei să o adaptăm (ex: 'scalează la 4 porții', 'fără lactate', 'adaptează la Airfryer')!",
                draft_snapshot=initial_draft,
                db_path=db_path,
            )
        return get_chat_session(sid, user_id, db_path=db_path)  # type: ignore[return-value]

    def process_user_message(
        self,
        user_id: int,
        session_id: str,
        user_text: str,
        image_path: str | None = None,
        user_preferences: dict[str, Any] | None = None,
        llm_caller: Callable[..., tuple[bool, dict[str, Any] | str]] | None = None,
        db_path: str | None = None,
    ) -> ChatTurnResult:
        session = get_chat_session(session_id, user_id, db_path=db_path)
        if not session:
            raise ValueError("Sesiunea de chat nu există.")

        clean_text = (user_text or "").strip()
        if not clean_text and image_path:
            clean_text = "Ce idei de rețete ai din ingredientele din această fotografie?"
        if not clean_text:
            raise ValueError("Mesajul nu poate fi gol.")

        prev_draft: RecipeDraftV2 | None = session.get("draft")
        prev_state: str = session.get("state") or ChatState.EMPTY

        append_chat_message(session_id, user_id, "user", clean_text, image_path=image_path, db_path=db_path)

        is_blocked, canned = check_local_guardrails(clean_text)
        if is_blocked:
            append_chat_message(
                session_id,
                user_id,
                "assistant",
                canned,
                draft_snapshot=prev_draft,
                db_path=db_path,
            )
            update_chat_session_state(
                session_id,
                user_id,
                state=ChatState.OFF_TOPIC_REFUSED,
                update_draft=False,
                db_path=db_path,
            )
            return ChatTurnResult(
                session_id=session_id,
                state=ChatState.OFF_TOPIC_REFUSED,
                intent="off_topic",
                assistant_message=canned,
                should_update_draft=False,
                draft=prev_draft,
                diff=None,
                open_questions=[],
                warnings=[],
            )

        history = get_session_messages(session_id, user_id, limit=20, db_path=db_path)
        prior_history = history[:-1] if history else []

        # Detect external recipe link (TikTok, Instagram, YouTube, or recipe blog)
        detected_url = extract_supported_recipe_url(clean_text)
        extra_link_context = ""
        audio_payload: tuple[str, str] | None = None
        if detected_url:
            link_data = extract_recipe_source_from_url(detected_url)
            if not link_data.get("ok"):
                err_msg = str(link_data.get("error") or "Nu am putut accesa acest link.")
                append_chat_message(
                    session_id,
                    user_id,
                    "assistant",
                    err_msg,
                    draft_snapshot=prev_draft,
                    db_path=db_path,
                )
                update_chat_session_state(
                    session_id,
                    user_id,
                    state=ChatState.CLARIFICATION_NEEDED,
                    warnings=[err_msg],
                    update_draft=False,
                    db_path=db_path,
                )
                return ChatTurnResult(
                    session_id=session_id,
                    state=ChatState.CLARIFICATION_NEEDED,
                    intent="clarify",
                    assistant_message=err_msg,
                    should_update_draft=False,
                    draft=prev_draft,
                    diff=None,
                    open_questions=["Poți lipi textul/descrierea rețetei sau încărca o poză?"],
                    warnings=[err_msg],
                )
            plat_label = str(link_data.get("platform") or "web").upper()
            extra_link_context = f"[CONȚINUT EXTRAS DIN LINK ({plat_label})]:\n{link_data.get('extracted_text', '')}"
            audio_payload = link_data.get("audio_payload")

        catalog_grounding = fetch_catalog_grounding(
            f"{clean_text} {extra_link_context[:200]}", current_draft=prev_draft, db_path=db_path
        )

        used_fallback = False
        error_detail: str | None = None
        raw_result: dict[str, Any] | None = None

        if llm_caller is not None:
            effective_prompt = f"{clean_text}\n\n{extra_link_context}" if extra_link_context else clean_text
            ok, res = llm_caller(prior_history, effective_prompt, prev_draft, user_preferences, image_path)
            if ok and isinstance(res, dict):
                raw_result = res
            else:
                used_fallback = True
                error_detail = str(res) if res else "Apel LLM eșuat."
        else:
            api_key, provider = get_configured_api_key()
            if api_key and provider == "gemini":
                ok, res = call_gemini_structured(
                    api_key,
                    prior_history,
                    clean_text,
                    prev_draft,
                    user_preferences,
                    image_path,
                    catalog_grounding=catalog_grounding,
                    extra_context=extra_link_context,
                    audio_payload=audio_payload,
                )
                if ok and isinstance(res, dict):
                    raw_result = res
                else:
                    used_fallback = True
                    error_detail = str(res) if res else "Eroare API Gemini."
            elif api_key and provider == "openai":
                ok, res = call_openai_structured(
                    api_key,
                    prior_history,
                    clean_text,
                    prev_draft,
                    user_preferences,
                    image_path,
                    catalog_grounding=catalog_grounding,
                    extra_context=extra_link_context,
                )
                if ok and isinstance(res, dict):
                    raw_result = res
                else:
                    used_fallback = True
                    error_detail = str(res) if res else "Eroare API OpenAI."
            else:
                used_fallback = True
                error_detail = "Cheia Gemini API nu este configurată în Cheie API sau security/.env."

        if raw_result is None:
            raw_result = deterministic_offline_turn(
                clean_text,
                current_draft=prev_draft,
                user_preferences=user_preferences,
                image_path=image_path,
            )

        intent = str(raw_result.get("intent") or "answer_question")
        assistant_msg = str(raw_result.get("assistant_message") or "").strip()
        should_update = bool(raw_result.get("should_update_draft"))
        open_questions = [str(q).strip() for q in (raw_result.get("open_questions") or []) if str(q).strip()]
        warnings = [str(w).strip() for w in (raw_result.get("warnings") or []) if str(w).strip()]
        warnings.extend(_detect_prompt_contradiction(clean_text, prev_draft))

        if intent == "off_topic":
            should_update = False

        next_draft = prev_draft
        diff: DraftDiff | None = None

        if should_update and isinstance(raw_result.get("updated_recipe"), dict):
            ok_val, norm_draft, val_errors, val_warnings = validate_and_normalize_recipe_draft(
                raw_result["updated_recipe"], require_publishable=False
            )
            if ok_val and norm_draft is not None:
                if prev_draft and prev_draft.forked_from_recipe_id and not norm_draft.forked_from_recipe_id:
                    norm_draft.forked_from_recipe_id = prev_draft.forked_from_recipe_id
                norm_draft.visibility = prev_draft.visibility if prev_draft else "draft"
                norm_draft = sanitize_no_video_links(norm_draft)
                norm_draft, accuracy_warnings = verify_culinary_accuracy(prev_draft, norm_draft, user_text=clean_text)
                diff = compute_recipe_diff(prev_draft, norm_draft)
                next_draft = norm_draft
                warnings.extend(val_warnings)
                warnings.extend(accuracy_warnings)
            else:
                fb = deterministic_offline_turn(
                    clean_text, current_draft=prev_draft, user_preferences=user_preferences, image_path=image_path
                )
                if fb.get("should_update_draft") and isinstance(fb.get("updated_recipe"), dict):
                    ok_fb, norm_fb, _, fb_warn = validate_and_normalize_recipe_draft(fb["updated_recipe"])
                    if ok_fb and norm_fb is not None:
                        diff = compute_recipe_diff(prev_draft, norm_fb)
                        next_draft = norm_fb
                        warnings.extend(fb_warn)
                        used_fallback = True
                if next_draft is prev_draft:
                    warnings.append("Actualizarea automată a draftului a fost respinsă: " + "; ".join(val_errors))
                    should_update = False

        if next_draft is not None:
            warnings.extend(_detect_profile_conflicts(next_draft, user_preferences))
        warnings = list(dict.fromkeys(w for w in warnings if w))

        if intent == "off_topic":
            next_state = ChatState.OFF_TOPIC_REFUSED
        elif next_draft is None:
            next_state = (
                ChatState.BRAINSTORMING
                if intent == "brainstorm"
                else (prev_state if prev_state != ChatState.EMPTY else ChatState.BRAINSTORMING)
            )
        elif open_questions or any("Conflict" in w or "contradic" in w.lower() for w in warnings):
            next_state = ChatState.CLARIFICATION_NEEDED
        else:
            pub_ok, _, _, _ = validate_and_normalize_recipe_draft(next_draft, require_publishable=True)
            if pub_ok:
                next_state = ChatState.READY_TO_SAVE
            elif prev_draft is None:
                next_state = ChatState.DRAFTING
            else:
                next_state = ChatState.REFINING

        if not assistant_msg:
            assistant_msg = (
                f"Am actualizat draft-ul pentru „{next_draft.title}”."
                if next_draft
                else "Cu ce rețetă vrei să începem?"
            )

        append_chat_message(
            session_id,
            user_id,
            "assistant",
            assistant_msg,
            draft_snapshot=next_draft,
            db_path=db_path,
        )
        new_title = next_draft.title if (next_draft and next_draft.title) else None
        update_chat_session_state(
            session_id,
            user_id,
            state=next_state,
            draft=next_draft,
            diff=diff if diff is not None else DraftDiff(),
            open_questions=open_questions,
            warnings=warnings,
            title=new_title,
            update_draft=True,
            db_path=db_path,
        )

        return ChatTurnResult(
            session_id=session_id,
            state=next_state,
            intent=intent,
            assistant_message=assistant_msg,
            should_update_draft=should_update,
            draft=next_draft,
            diff=diff,
            open_questions=open_questions,
            warnings=warnings,
            used_fallback=used_fallback,
            error_detail=error_detail,
        )

    def apply_manual_draft_edit(
        self,
        user_id: int,
        session_id: str,
        edited_data: dict[str, Any] | RecipeDraftV2,
        db_path: str | None = None,
    ) -> tuple[bool, RecipeDraftV2 | list[str]]:
        session = get_chat_session(session_id, user_id, db_path=db_path)
        if not session:
            return False, ["Sesiunea nu există."]

        ok, norm_draft, errors, warnings = validate_and_normalize_recipe_draft(edited_data)
        if not ok or norm_draft is None:
            return False, errors

        prev_draft: RecipeDraftV2 | None = session.get("draft")
        diff = compute_recipe_diff(prev_draft, norm_draft)
        update_chat_session_state(
            session_id,
            user_id,
            state=ChatState.READY_TO_SAVE,
            draft=norm_draft,
            diff=diff,
            warnings=warnings,
            title=norm_draft.title,
            update_draft=True,
            db_path=db_path,
        )
        return True, norm_draft

    def undo_last_draft_change(
        self,
        user_id: int,
        session_id: str,
        db_path: str | None = None,
    ) -> tuple[bool, RecipeDraftV2 | str]:
        session = get_chat_session(session_id, user_id, db_path=db_path)
        if not session:
            return False, "Sesiunea nu există."
        current_draft: RecipeDraftV2 | None = session.get("draft")
        prev_snapshot = get_previous_draft_snapshot(session_id, user_id, current_draft, db_path=db_path)
        if prev_snapshot is None:
            return False, "Nu există o versiune anterioară la care să revii."

        diff = compute_recipe_diff(current_draft, prev_snapshot)
        update_chat_session_state(
            session_id,
            user_id,
            state=ChatState.REFINING,
            draft=prev_snapshot,
            diff=diff,
            title=prev_snapshot.title,
            update_draft=True,
            db_path=db_path,
        )
        append_chat_message(
            session_id,
            user_id,
            "system",
            f"Revenit la versiunea anterioară a rețetei „{prev_snapshot.title}”.",
            draft_snapshot=prev_snapshot,
            db_path=db_path,
        )
        return True, prev_snapshot

    def save_session_draft_as_recipe(
        self,
        user_id: int,
        session_id: str,
        visibility: str = "private",
        db_path: str | None = None,
    ) -> tuple[bool, int | list[str]]:
        session = get_chat_session(session_id, user_id, db_path=db_path)
        if not session or not session.get("draft"):
            return False, ["Nu există niciun draft de rețetă de salvat în această conversație."]

        draft: RecipeDraftV2 = session["draft"]
        draft.visibility = visibility if visibility in ("draft", "private", "public") else "private"
        require_pub = draft.visibility == "public"

        ok, norm_draft, errors, _warnings = validate_and_normalize_recipe_draft(
            draft, require_publishable=require_pub
        )
        if not ok or norm_draft is None:
            return False, errors

        target_id = session.get("target_recipe_id")
        if target_id:
            existing = get_recipe_by_id(target_id, viewer_user_id=user_id, db_path=db_path)
            if existing and existing["created_by_user_id"] == user_id:
                ok_upd, errs = update_recipe_v2(user_id, target_id, norm_draft, db_path=db_path)
                if not ok_upd:
                    return False, errs
                final_state = ChatState.PUBLISHED if norm_draft.visibility == "public" else ChatState.SAVED
                update_chat_session_state(
                    session_id,
                    user_id,
                    state=final_state,
                    draft=norm_draft,
                    target_recipe_id=target_id,
                    update_draft=True,
                    db_path=db_path,
                )
                return True, target_id

        ok_create, res = create_recipe_v2(
            user_id, norm_draft, source_chat_session_id=session_id, db_path=db_path
        )
        if not ok_create:
            return False, res  # type: ignore[return-value]

        recipe_id = int(res)  # type: ignore[arg-type]
        final_state = ChatState.PUBLISHED if norm_draft.visibility == "public" else ChatState.SAVED
        update_chat_session_state(
            session_id,
            user_id,
            state=final_state,
            draft=norm_draft,
            target_recipe_id=recipe_id,
            update_draft=True,
            db_path=db_path,
        )
        return True, recipe_id
