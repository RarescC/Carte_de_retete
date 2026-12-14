"""
Access Control, Input Sanitization, Allergy Safety Constants & Non-Culinary AI Guardrails.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlparse


URL_PATTERN = re.compile(r"https?://\S+|www\.\S+|youtu\.be/\S+|youtube\.com/\S+", re.IGNORECASE)

NON_CULINARY_PATTERNS = [
    r"\b(rezolv[aăe]|calculeaz[aăe]|simplific[aă]|integreaz[aă])\b.*\b(ecua[tț]|integral|derivat|matematic|fizic|vitez|accelera[tț]|energie|for[tț]|frac[tț]|problem)",
    r"\b(matematic[aăe]?|fizic[aăe]?|algebr[aă]|geometri[aă]|trigonometri[aă]|calculus|ecua[tț]i[iea]?)\b",
    r"\b(newton|pitagora|einstein|ohm|termodinamic[aă]|relativitat|cuantic[aă]|gravita[tț]i)\b",
    r"\b(f[aă]-mi tema|ajut[aă]-m[aă] la tema|tema la mate|tema la fizic[aă]|problema la fizic[aă]|problema la mate)\b",
    r"^\s*[\d\s\+\-\*\/\^\(\)\=\.xXyYzZ\>\<\%\?]{3,}\s*$",
]

ALLERGY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "gluten": (
        "făină", "faina", "grâu", "grau", "paste", "spaghete", "penne",
        "pesmet", "lipie", "tortilla", "pâine", "paine", "ovăz", "ovaz",
    ),
    "lactoză": (
        "lapte", "unt", "brânză", "branza", "smântână", "smantana", "iaurt",
        "skyr", "parmezan", "cheddar", "feta", "halloumi", "cottage", "cașcaval", "cascaval",
    ),
    "nuci/arahide": ("nuci", "nucă", "nuca", "arahide", "alune", "migdale", "caju", "fistic"),
    "fructe de mare": ("creveți", "creveti", "calamar", "midii", "scoici", "homar"),
    "ouă": ("ou", "ouă", "oua", "albuș", "albus", "gălbenuș", "galbenus"),
    "soia": ("soia", "tofu", "sos de soia", "edamame"),
}


def can_view_recipe(created_by_user_id: int | None, visibility: str, viewer_user_id: int | None) -> bool:
    if visibility == "public":
        return True
    return viewer_user_id is not None and created_by_user_id == viewer_user_id


def can_modify_recipe(created_by_user_id: int | None, user_id: int | None) -> bool:
    return user_id is not None and created_by_user_id == user_id


def check_local_guardrails(prompt_text: str) -> tuple[bool, str]:
    clean = (prompt_text or "").strip().lower()
    for pat in NON_CULINARY_PATTERNS:
        if re.search(pat, clean):
            return True, (
                "Sunt doar un asistent culinar! Mă pricep exclusiv la rețete, gătit, "
                "electrocasnice și ingrediente din bucătărie.\n\n"
                "Nu te pot ajuta cu matematică, fizică sau alte teme non-culinare, "
                "dar dacă vrei să pregătim o masă delicioasă, spune-mi ce ingrediente ai în frigider!"
            )
    return False, ""


def strip_urls_and_promo_lines(text: str) -> str:
    """Remove any URLs, YouTube links, or social promos from text."""
    cleaned_lines: list[str] = []
    promo_kws = ("subscribe", "abonează", "aboneaza", "urmărește", "urmareste", "instagram", "facebook", "tiktok", "click pe link")
    for line in (text or "").splitlines():
        line_no_url = URL_PATTERN.sub("", line).strip()
        if not line_no_url:
            continue
        low = line_no_url.lower()
        if any(p in low for p in promo_kws):
            continue
        cleaned_lines.append(line_no_url)
    return "\n".join(cleaned_lines)


def sanitize_no_video_links(draft: Any) -> Any:
    """Strip any residual URLs or video references from a RecipeDraftV2 object."""
    draft.title = URL_PATTERN.sub("", draft.title).strip()
    draft.summary = URL_PATTERN.sub("", draft.summary).strip()
    for ing in draft.ingredients:
        ing.name = URL_PATTERN.sub("", ing.name).strip()
        ing.notes = URL_PATTERN.sub("", ing.notes).strip()
    for st in draft.steps:
        st.instruction = URL_PATTERN.sub("", st.instruction).strip()
    return draft


def validate_comment_body(body: str) -> tuple[bool, str]:
    clean = (body or "").strip()
    if len(clean) < 2:
        return False, "Comentariul trebuie să conțină cel puțin 2 caractere."
    if len(clean) > 1000:
        return False, "Comentariul nu poate depăși 1000 de caractere."
    return True, clean


def validate_profile_update(display_name: str, username: str, bio: str) -> tuple[bool, dict[str, str] | str]:
    clean_display = (display_name or "").strip()
    clean_username = (username or "").strip().lower()
    clean_bio = (bio or "").strip()

    if len(clean_display) < 2 or len(clean_display) > 50:
        return False, "Numele afișat trebuie să aibă între 2 și 50 de caractere."
    if not re.match(r"^[a-z0-9_.-]{3,30}$", clean_username):
        return False, "Username-ul trebuie să aibă 3–30 caractere (litere mici, cifre, _, ., -)."
    if len(clean_bio) > 300:
        return False, "Bio-ul nu poate depăși 300 de caractere."
    return True, {
        "display_name": clean_display,
        "username": clean_username,
        "bio": clean_bio,
    }


def extract_supported_recipe_url(text: str) -> str | None:
    """Extract the first http(s) URL from a chat message, stripping trailing punctuation."""
    match = re.search(r"https?://[^\s<>\"']+", text or "", re.IGNORECASE)
    if not match:
        return None
    return match.group(0).rstrip(".,!?;:)]}")


def is_safe_public_recipe_url(url: str) -> tuple[bool, str]:
    """
    Validate that an external recipe URL is strictly public http(s) (blocks SSRF targets:
    localhost, loopback, link-local cloud metadata 169.254.169.254, and private LAN IPs).
    """
    if not url or not isinstance(url, str):
        return False, "Link invalid."
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False, "Link-ul nu a putut fi interpretat."

    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Sunt acceptate doar link-uri web http:// sau https://."

    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host:
        return False, "Domeniu invalid sau local."

    blocked_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}
    if host in blocked_hosts or host.endswith(".local") or host.endswith(".internal"):
        return False, "Accesul la adrese locale sau interne nu este permis."

    try:
        ip_obj = ipaddress.ip_address(host)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
        ):
            return False, "Accesul la adrese IP private nu este permis."
    except ValueError:
        pass

    return True, url.strip()
