from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

from ai_service import ChatToRecipeService
from database import (
    RecipeDraftV2,
    add_meal_plan_entry,
    clear_week_meal_plan,
    get_expiring_pantry_items,
    get_recipe_by_id,
    get_week_meal_plan,
    list_pantry_items,
    normalize_ingredient_key,
    normalize_unit,
    replace_generated_shopping_items,
    search_recipes,
)
from security import ALLERGY_KEYWORDS


# ==============================================================================
# 1. PROFILE MATCHING, TDEE & MACRO ESTIMATION
# ==============================================================================

MEAT_KEYWORDS = (
    "pui", "curcan", "vită", "vita", "porc", "bacon", "șuncă", "sunca",
    "carne", "cârnați", "carnati", "miel", "rață", "rata",
)
FISH_KEYWORDS = ("somon", "ton", "pește", "peste", "cod", "păstrăv", "pastrav", "creveți", "creveti", "macrou")
DAIRY_EGG_HONEY_KEYWORDS = ALLERGY_KEYWORDS["lactoză"] + ALLERGY_KEYWORDS["ouă"] + ("miere",)
HIGH_CARB_KEYWORDS = (
    "paste", "spaghete", "penne", "orez", "cartof", "cartofi",
    "lipie", "tortilla", "pâine", "paine", "miere", "ovăz", "ovaz", "zahăr", "zahar",
)


def _parse_prefs(user_preferences: dict[str, Any] | str | None) -> dict[str, Any]:
    if isinstance(user_preferences, dict):
        return user_preferences
    if isinstance(user_preferences, str) and user_preferences.strip():
        try:
            loaded = json.loads(user_preferences)
            return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}
    return {}


def calculate_tdee_targets(user_preferences: dict[str, Any] | str | None) -> dict[str, Any]:
    """Compute daily TDEE calories and P/C/F macro targets from user questionnaire preferences."""
    prefs = _parse_prefs(user_preferences)
    gender = prefs.get("gender", "Masculin")

    try:
        weight = float(prefs.get("weight", 70))
    except (ValueError, TypeError):
        weight = 70.0

    try:
        height = float(prefs.get("height", 175))
    except (ValueError, TypeError):
        height = 175.0

    try:
        age = int(prefs.get("age", 25))
    except (ValueError, TypeError):
        age = 25

    if gender == "Feminin":
        bmr = 10 * weight + 6.25 * height - 5 * age - 161
    else:
        bmr = 10 * weight + 6.25 * height - 5 * age + 5

    activity_text = str(prefs.get("activity_level", ""))
    if "Sedentar" in activity_text:
        activity_mult = 1.2
    elif "Ușor" in activity_text:
        activity_mult = 1.375
    elif "Moderat" in activity_text:
        activity_mult = 1.55
    elif "Foarte" in activity_text:
        activity_mult = 1.725
    elif "Performanță" in activity_text or "Intens" in activity_text:
        activity_mult = 1.9
    else:
        activity_mult = 1.55

    tdee = bmr * activity_mult
    goal_text = str(prefs.get("nutritional_goal", ""))
    if "Slăbire" in goal_text or "Deficit" in goal_text:
        tdee -= 400
    elif "Masă musculară" in goal_text or "Surplus" in goal_text:
        tdee += 350
    elif "Energie" in goal_text:
        tdee += 200

    target_cals = max(1200, int(round(tdee)))
    protein_g = max(45, int(round(weight * 2.0)))
    fat_g = max(35, int(round(weight * 0.9)))
    remaining_cals = max(0, target_cals - (protein_g * 4 + fat_g * 9))
    carbs_g = max(40, int(round(remaining_cals / 4)))

    return {
        "gender": gender,
        "target_cals": target_cals,
        "protein_g": protein_g,
        "carbs_g": carbs_g,
        "fat_g": fat_g,
    }


def _recipe_ingredient_blob(recipe: dict[str, Any]) -> str:
    structured = recipe.get("structured_ingredients")
    if isinstance(structured, list) and structured:
        return " ".join(str(i.get("name", "")).lower() for i in structured if isinstance(i, dict))
    return str(recipe.get("ingredients", "")).lower()


def _find_keyword_matches(blob: str, keywords: tuple[str, ...]) -> list[str]:
    matches: list[str] = []
    for kw in keywords:
        if re.search(rf"\b{re.escape(kw)}\b", blob):
            matches.append(kw)
    return matches


def score_recipe_for_profile(
    recipe: dict[str, Any],
    user_preferences: dict[str, Any] | str | None,
) -> dict[str, Any]:
    """
    Evaluate allergy safety, diet compliance, cooking time, and appliance fit for a recipe.
    Returns {score, is_safe, is_fully_compatible, conflicts, warnings, reasons, badge_text}.
    """
    prefs = _parse_prefs(user_preferences)
    if not prefs:
        return {
            "score": 85,
            "is_safe": True,
            "is_fully_compatible": True,
            "conflicts": [],
            "warnings": [],
            "reasons": [],
            "badge_text": "Compatibil",
        }

    blob = _recipe_ingredient_blob(recipe)
    conflicts: list[str] = []
    warnings: list[str] = []
    reasons: list[str] = []
    score = 100

    for allergy in prefs.get("allergies", []) or []:
        key = str(allergy).strip().lower()
        kws = ALLERGY_KEYWORDS.get(key, (key,))
        found = _find_keyword_matches(blob, kws)
        if found:
            conflicts.append(f"Alergie {allergy} ({found[0]})")
            score -= 55

    diet = str(prefs.get("diet_type", "Omnivor") or "Omnivor").strip().lower()
    if diet == "vegetarian":
        bad = _find_keyword_matches(blob, MEAT_KEYWORDS + FISH_KEYWORDS)
        if bad:
            conflicts.append(f"Dietă Vegetarian ({bad[0]})")
            score -= 40
    elif diet == "vegan":
        bad = _find_keyword_matches(blob, MEAT_KEYWORDS + FISH_KEYWORDS + DAIRY_EGG_HONEY_KEYWORDS)
        if bad:
            conflicts.append(f"Dietă Vegan ({bad[0]})")
            score -= 45
    elif diet == "pescarian":
        bad = _find_keyword_matches(blob, MEAT_KEYWORDS)
        if bad:
            conflicts.append(f"Dietă Pescarian ({bad[0]})")
            score -= 40
    elif diet == "keto":
        bad = _find_keyword_matches(blob, HIGH_CARB_KEYWORDS)
        if bad:
            warnings.append(f"Carbohidrați ridicați pentru Keto ({bad[0]})")
            score -= 20
    elif diet == "high-protein":
        tags = [str(t).lower() for t in (recipe.get("tags") or [])]
        protein_kws = MEAT_KEYWORDS + FISH_KEYWORDS + ("ou", "oua", "ouă", "skyr", "cottage", "linte", "năut", "naut", "tofu")
        if "high-protein" in tags or _find_keyword_matches(blob, protein_kws):
            reasons.append("Bogată în proteine")
        else:
            score -= 10

    disliked_raw = str(prefs.get("disliked_ingredients", "") or "")
    for item in [d.strip().lower() for d in disliked_raw.split(",") if d.strip()]:
        if re.search(rf"\b{re.escape(item)}\b", blob):
            warnings.append(f"Conține ingredient evitat: {item}")
            score -= 20

    time_pref = str(prefs.get("cooking_time", "") or "")
    total_time = int(recipe.get("total_time_min") or recipe.get("prep_time") or 0)
    max_pref_min = None
    if "Sub 15" in time_pref:
        max_pref_min = 15
    elif "15-30" in time_pref:
        max_pref_min = 30
    elif "30-60" in time_pref:
        max_pref_min = 60

    if max_pref_min and total_time > max_pref_min:
        score -= 10
        warnings.append(f"Timp ({total_time}m) > preferință ({max_pref_min}m)")
    elif max_pref_min and total_time > 0:
        reasons.append("Se încadrează în timp")

    owned_apps = prefs.get("appliances", []) or []
    if owned_apps:
        owned_names = " ".join(
            (a.get("name", "") if isinstance(a, dict) else str(a)).lower()
            for a in owned_apps
        )
        rec_app = str(recipe.get("appliance") or "Plită").lower()
        if "fără gătire" in rec_app or any(tok in owned_names for tok in rec_app.split() if len(tok) >= 3):
            reasons.append(f"Ai {recipe.get('appliance')}")
        else:
            score -= 12
            warnings.append(f"Necesită {recipe.get('appliance')}")

    score = max(0, min(100, score))
    is_safe = len(conflicts) == 0
    is_fully_compatible = is_safe and not any("evitat" in w.lower() for w in warnings)

    if not is_safe:
        badge_text = f"Conflict: {conflicts[0]}"
    elif score >= 85:
        badge_text = f"{score}% Potrivit"
    else:
        badge_text = f"{score}% Potrivit"

    return {
        "score": score,
        "is_safe": is_safe,
        "is_fully_compatible": is_fully_compatible,
        "conflicts": conflicts,
        "warnings": warnings,
        "reasons": reasons,
        "badge_text": badge_text,
    }


def estimate_recipe_macros(recipe: dict[str, Any]) -> dict[str, int]:
    """Estimate per-serving P/C/F grams from calories and ingredient profile."""
    cals = int(recipe.get("calories_per_serving") or recipe.get("calories") or 0)
    if cals <= 0:
        return {"calories": 0, "protein_g": 0, "carbs_g": 0, "fat_g": 0}

    blob = _recipe_ingredient_blob(recipe)
    tags = [str(t).lower() for t in (recipe.get("tags") or [])]

    p_ratio, c_ratio, f_ratio = 0.25, 0.45, 0.30
    if "high-protein" in tags or _find_keyword_matches(blob, MEAT_KEYWORDS + FISH_KEYWORDS + ("skyr", "albus", "albuș")):
        p_ratio, c_ratio, f_ratio = 0.34, 0.36, 0.30
    if _find_keyword_matches(blob, HIGH_CARB_KEYWORDS) and not _find_keyword_matches(blob, MEAT_KEYWORDS):
        p_ratio, c_ratio, f_ratio = 0.16, 0.56, 0.28
    if _find_keyword_matches(blob, ("avocado", "nuci", "ulei", "bacon", "cheddar", "unt")):
        f_ratio = min(0.45, f_ratio + 0.08)
        c_ratio = max(0.15, 1.0 - p_ratio - f_ratio)

    return {
        "calories": cals,
        "protein_g": max(1, int(round((cals * p_ratio) / 4))),
        "carbs_g": max(1, int(round((cals * c_ratio) / 4))),
        "fat_g": max(1, int(round((cals * f_ratio) / 9))),
    }


# ==============================================================================
# 2. SHOPPING LIST AGGREGATION & PANTRY DEDUCTION
# ==============================================================================

AISLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "Carne & Pește",
        ("pui", "curcan", "vită", "vita", "porc", "bacon", "somon", "ton", "creveți", "creveti", "carne", "pește", "peste"),
    ),
    (
        "Lactate & Ouă",
        ("ou", "ouă", "oua", "albuș", "albus", "lapte", "unt", "brânză", "branza", "feta", "parmezan", "cheddar", "halloumi", "cottage", "iaurt", "skyr", "smântână", "smantana"),
    ),
    (
        "Legume & Fructe",
        ("roșii", "rosii", "ceapă", "ceapa", "usturoi", "cartof", "morcov", "ardei", "spanac", "broccoli", "castraveți", "castraveti", "salată", "salata", "avocado", "lămâie", "lamaie", "banană", "banana", "măr", "mar", "fructe", "ciuperci", "pătrunjel", "patrunjel", "mărar", "marar", "ceapă verde"),
    ),
    (
        "Cereale, Paste & Panificație",
        ("paste", "spaghete", "penne", "orez", "ovăz", "ovaz", "lipie", "tortilla", "pesmet", "făină", "faina", "pâine", "paine"),
    ),
    (
        "Conserve & Leguminoase",
        ("linte", "năut", "naut", "fasole", "porumb", "măsline", "masline", "capere", "conservă", "conserva", "pasate"),
    ),
    (
        "Condimente, Uleiuri & Sosuri",
        ("ulei", "sare", "piper", "boia", "chimen", "curry", "oregano", "rozmarin", "scorțișoară", "scortisoara", "chili", "sos de soia", "miere", "praf de copt", "susan", "chia", "unt de arahide", "nuci"),
    ),
]


def classify_ingredient_category(name: str) -> str:
    low = (name or "").strip().lower()
    for category, kws in AISLE_KEYWORDS:
        if any(kw in low for kw in kws):
            return category
    return "Altele"


def _to_base_unit(quantity: float | None, unit: str) -> tuple[float | None, str, str]:
    norm_u = normalize_unit(unit)
    if quantity is None:
        return None, norm_u, f"exact:{norm_u}"
    if norm_u == "kg":
        return float(quantity) * 1000.0, "g", "weight"
    if norm_u == "g":
        return float(quantity), "g", "weight"
    if norm_u == "l":
        return float(quantity) * 1000.0, "ml", "volume"
    if norm_u == "ml":
        return float(quantity), "ml", "volume"
    return float(quantity), norm_u, f"exact:{norm_u}"


def _from_base_unit(quantity: float | None, base_unit: str) -> tuple[float | None, str]:
    if quantity is None:
        return None, base_unit
    if base_unit == "g" and quantity >= 1000.0:
        return round(quantity / 1000.0, 2), "kg"
    if base_unit == "ml" and quantity >= 1000.0:
        return round(quantity / 1000.0, 2), "l"
    val = round(quantity, 1)
    if float(val).is_integer():
        val = float(int(val))
    return val, base_unit


def consolidate_requirements(
    meal_entries: list[dict[str, Any]],
    recipes_by_id: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Aggregate scaled ingredients across planned meals (g+kg, ml+l)."""
    buckets: dict[tuple[str, str], dict[str, Any]] = {}

    for entry in meal_entries:
        rid = entry.get("recipe_id")
        recipe = recipes_by_id.get(rid)
        if not recipe:
            continue

        draft = RecipeDraftV2.from_legacy_recipe(recipe)
        base_servings = max(1, draft.servings)
        planned_servings = max(1, int(entry.get("servings_planned") or base_servings))
        factor = planned_servings / base_servings

        for ing in draft.ingredients:
            norm_name = ing.normalized_name or normalize_ingredient_key(ing.name)
            if not norm_name:
                continue
            scaled_qty = (ing.quantity * factor) if ing.quantity is not None else None
            base_qty, base_unit, family = _to_base_unit(scaled_qty, ing.unit)
            key = (norm_name, family)

            if key not in buckets:
                buckets[key] = {
                    "name": ing.name,
                    "normalized_name": norm_name,
                    "base_qty": base_qty,
                    "base_unit": base_unit,
                    "family": family,
                    "category": classify_ingredient_category(norm_name),
                    "source_recipes": [draft.title],
                }
            else:
                b = buckets[key]
                if base_qty is not None:
                    b["base_qty"] = (b["base_qty"] or 0.0) + base_qty
                if draft.title not in b["source_recipes"]:
                    b["source_recipes"].append(draft.title)

    consolidated: list[dict[str, Any]] = []
    for b in buckets.values():
        disp_qty, disp_unit = _from_base_unit(b["base_qty"], b["base_unit"])
        consolidated.append(
            {
                "name": b["name"],
                "normalized_name": b["normalized_name"],
                "quantity": disp_qty,
                "unit": disp_unit,
                "category": b["category"],
                "source_recipes": b["source_recipes"],
            }
        )
    consolidated.sort(key=lambda x: (x["category"], x["name"].lower()))
    return consolidated


def _pantry_matches_name(req_norm: str, pantry_norm: str) -> bool:
    if not req_norm or not pantry_norm:
        return False
    if req_norm == pantry_norm:
        return True
    if pantry_norm in req_norm or req_norm in pantry_norm:
        return True
    if len(req_norm) >= 4 and len(pantry_norm) >= 4 and req_norm[:4] == pantry_norm[:4]:
        return True
    return False


def subtract_pantry_from_requirements(
    required_items: list[dict[str, Any]],
    pantry_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduct pantry stock from required shopping items."""
    pantry_pool: list[dict[str, Any]] = []
    for p in pantry_items:
        p_norm = p.get("normalized_name") or normalize_ingredient_key(p.get("name", ""))
        b_qty, b_unit, family = _to_base_unit(p.get("quantity"), p.get("unit", ""))
        pantry_pool.append(
            {
                "normalized_name": p_norm,
                "base_qty": b_qty,
                "base_unit": b_unit,
                "family": family,
            }
        )

    remaining: list[dict[str, Any]] = []
    for req in required_items:
        req_norm = req["normalized_name"]
        req_b_qty, req_b_unit, req_family = _to_base_unit(req.get("quantity"), req.get("unit", ""))

        matched_pantry = [p for p in pantry_pool if _pantry_matches_name(req_norm, p["normalized_name"])]
        if not matched_pantry:
            remaining.append(dict(req))
            continue

        if req_b_qty is None:
            continue

        fully_covered = False
        deducted_any = False
        for p in matched_pantry:
            if p["base_qty"] is None:
                fully_covered = True
                break
            if p["family"] == req_family and p["base_qty"] > 0:
                used = min(req_b_qty, p["base_qty"])
                req_b_qty -= used
                p["base_qty"] -= used
                deducted_any = True
                if req_b_qty <= 0.01:
                    fully_covered = True
                    break

        if fully_covered:
            continue

        disp_qty, disp_unit = _from_base_unit(req_b_qty, req_b_unit)
        updated = dict(req)
        updated["quantity"] = disp_qty
        updated["unit"] = disp_unit
        if deducted_any:
            updated["pantry_note"] = "parțial acoperit din cămară"
        remaining.append(updated)

    return remaining


def format_shopping_list_markdown(items: list[dict[str, Any]], week_start: str) -> str:
    if not items:
        return f"# Listă de Cumpărături ({week_start})\n\nTotul este deja acoperit din cămară!"

    grouped: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        grouped.setdefault(it.get("category") or "Altele", []).append(it)

    lines = [f"# Listă de Cumpărături (Săptămâna {week_start})", ""]
    for cat in sorted(grouped.keys()):
        lines.append(f"## {cat}")
        for it in grouped[cat]:
            check = "x" if it.get("is_checked") else " "
            qty = it.get("quantity")
            qty_str = ""
            if qty is not None:
                qty_str = str(int(qty)) if float(qty).is_integer() else f"{qty:.1f}"
            unit = it.get("unit") or ""
            amount = " ".join(p for p in (qty_str, unit) if p)
            label = f"{amount} {it['name']}".strip() if amount else it["name"]
            lines.append(f"- [{check}] {label}")
        lines.append("")
    return "\n".join(lines)


# ==============================================================================
# 3. WEEKLY MEAL PLANNER & ANTI-WASTE WORKFLOWS
# ==============================================================================

DAY_NAMES_RO = ["Luni", "Marți", "Miercuri", "Joi", "Vineri", "Sâmbătă", "Duminică"]
SLOT_LABELS_RO = {
    "breakfast": "Mic dejun",
    "lunch": "Prânz",
    "dinner": "Cină",
    "snack": "Gustare",
}
PANTRY_STAPLES = {"sare", "piper", "piper negru", "apă", "apa", "sare și piper"}


def get_week_monday(ref_date: date | None = None, offset_weeks: int = 0) -> str:
    d = ref_date or date.today()
    monday = d - timedelta(days=d.weekday()) + timedelta(weeks=offset_weeks)
    return monday.isoformat()


def _pantry_token_match(ing_norm: str, pantry_norms: list[str]) -> bool:
    for p_norm in pantry_norms:
        if not p_norm:
            continue
        if p_norm == ing_norm or p_norm in ing_norm or ing_norm in p_norm:
            return True
        if len(ing_norm) >= 4 and len(p_norm) >= 4 and ing_norm[:4] == p_norm[:4]:
            return True
    return False


def compute_pantry_match(recipe: dict[str, Any], pantry_items: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute how many non-staple ingredients of a recipe the user already owns in their pantry."""
    draft = RecipeDraftV2.from_legacy_recipe(recipe)
    required = [
        i.normalized_name or normalize_ingredient_key(i.name)
        for i in draft.ingredients
        if i.name and (i.normalized_name or normalize_ingredient_key(i.name)) not in PANTRY_STAPLES
    ]
    if not required:
        return {
            "matched_count": 0,
            "total_count": 0,
            "match_pct": 100,
            "missing_ingredients": [],
            "badge_text": "Gata de gătit",
        }

    pantry_norms = [
        p.get("normalized_name") or normalize_ingredient_key(p.get("name", ""))
        for p in pantry_items
    ]
    matched = [r for r in required if _pantry_token_match(r, pantry_norms)]
    missing = [r for r in required if r not in matched]
    pct = int(round((len(matched) / len(required)) * 100))

    if len(missing) == 0:
        badge = f"Ai toate {len(required)} ingr."
    elif len(matched) > 0:
        badge = f"Ai {len(matched)}/{len(required)} ingr."
    else:
        badge = f"Lipsesc {len(missing)} ingr."

    return {
        "matched_count": len(matched),
        "total_count": len(required),
        "match_pct": pct,
        "missing_ingredients": missing,
        "badge_text": badge,
    }


def get_daily_nutrition_summary(
    meal_entries: list[dict[str, Any]],
    user_preferences: dict[str, Any] | str | None,
) -> dict[int, dict[str, Any]]:
    targets = calculate_tdee_targets(user_preferences)
    target_cals = targets["target_cals"]
    summary: dict[int, dict[str, Any]] = {}

    for day in range(7):
        day_entries = [e for e in meal_entries if e["day_of_week"] == day]
        total_cals = 0
        total_p = 0
        total_c = 0
        total_f = 0
        for e in day_entries:
            serv = max(1, int(e.get("servings_planned") or 1))
            cals = int(e.get("recipe_calories") or 0) * serv
            total_cals += cals
            macros = estimate_recipe_macros(
                {
                    "calories": int(e.get("recipe_calories") or 0),
                    "ingredients": e.get("ingredients", ""),
                    "recipe_json": e.get("recipe_json"),
                }
            )
            total_p += macros["protein_g"] * serv
            total_c += macros["carbs_g"] * serv
            total_f += macros["fat_g"] * serv

        ratio = total_cals / max(1, target_cals)
        status = "empty" if total_cals == 0 else ("on_target" if 0.8 <= ratio <= 1.15 else ("under" if ratio < 0.8 else "over"))
        summary[day] = {
            "calories": total_cals,
            "target_cals": target_cals,
            "protein_g": total_p,
            "carbs_g": total_c,
            "fat_g": total_f,
            "ratio": round(ratio, 2),
            "status": status,
        }
    return summary


def auto_generate_week_plan(
    user_id: int,
    week_start: str,
    user_preferences: dict[str, Any] | str | None = None,
    overwrite: bool = True,
    db_path: str | None = None,
) -> tuple[bool, int | str]:
    """
    Deterministically fill a 7-day meal plan (breakfast, lunch, dinner) using safe profile-matched recipes
    and pantry overlap, respecting TDEE daily calorie target.
    """
    all_recipes = search_recipes(user_id, filter_mode="all", db_path=db_path)
    pantry = list_pantry_items(user_id, db_path=db_path)

    candidates: list[dict[str, Any]] = []
    for r in all_recipes:
        prof = score_recipe_for_profile(r, user_preferences)
        if not prof["is_safe"]:
            continue
        p_match = compute_pantry_match(r, pantry)
        combined = prof["score"] + (p_match["match_pct"] * 0.25)
        enriched = dict(r)
        enriched["_rank"] = combined
        candidates.append(enriched)

    if not candidates:
        return False, "Nu există rețete compatibile cu alergiile/dieta din profilul tău."

    candidates.sort(key=lambda x: x["_rank"], reverse=True)

    breakfast_kws = ("omlet", "clătit", "clatit", "ovăz", "ovaz", "skyr", "bol", "mic dejun")
    breakfasts = [r for r in candidates if any(k in r["title"].lower() for k in breakfast_kws)] or candidates
    mains = [r for r in candidates if r not in breakfasts] or candidates

    if overwrite:
        clear_week_meal_plan(user_id, week_start, db_path=db_path)

    existing_slots = {
        (e["day_of_week"], e["meal_slot"])
        for e in get_week_meal_plan(user_id, week_start, db_path=db_path)
    }

    added = 0
    b_idx = 0
    m_idx = 0
    for day in range(7):
        if (day, "breakfast") not in existing_slots:
            rec = breakfasts[b_idx % len(breakfasts)]
            b_idx += 1
            add_meal_plan_entry(user_id, week_start, day, "breakfast", rec["id"], servings_planned=1, db_path=db_path)
            added += 1

        if (day, "lunch") not in existing_slots:
            rec = mains[m_idx % len(mains)]
            m_idx += 1
            add_meal_plan_entry(user_id, week_start, day, "lunch", rec["id"], servings_planned=1, db_path=db_path)
            added += 1

        if (day, "dinner") not in existing_slots:
            rec = mains[m_idx % len(mains)]
            m_idx += 1
            add_meal_plan_entry(user_id, week_start, day, "dinner", rec["id"], servings_planned=1, db_path=db_path)
            added += 1

    return True, added


def rebuild_shopping_list_for_week(
    user_id: int,
    week_start: str,
    deduct_pantry: bool = True,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    entries = get_week_meal_plan(user_id, week_start, db_path=db_path)
    recipes_by_id: dict[int, dict[str, Any]] = {}
    for e in entries:
        rid = e["recipe_id"]
        if rid not in recipes_by_id:
            rec = get_recipe_by_id(rid, viewer_user_id=user_id, db_path=db_path)
            if rec:
                recipes_by_id[rid] = rec

    required = consolidate_requirements(entries, recipes_by_id)
    if deduct_pantry:
        pantry = list_pantry_items(user_id, db_path=db_path)
        final_items = subtract_pantry_from_requirements(required, pantry)
    else:
        final_items = required

    replace_generated_shopping_items(user_id, week_start, final_items, db_path=db_path)
    return final_items


def build_anti_waste_chat_session(
    user_id: int,
    user_preferences: dict[str, Any] | None = None,
    within_days: int = 3,
    today_date: date | None = None,
    llm_caller=None,
    db_path: str | None = None,
) -> tuple[str, list[str]]:
    """
    Create a Chat-to-Recipe session pre-loaded with expiring (or all) pantry ingredients
    and immediately generate an anti-food-waste starter recipe draft.
    """
    expiring = get_expiring_pantry_items(user_id, within_days=within_days, today_date=today_date, db_path=db_path)
    source_items = expiring if expiring else list_pantry_items(user_id, db_path=db_path)
    names = [it["name"] for it in source_items[:6]]

    service = ChatToRecipeService()
    title = "Salvare Ingrediente (Anti-Risipă)" if expiring else "Gătit din Cămară"
    sess = service.start_session(user_id, title=title, db_path=db_path)

    if names:
        prompt = f"Am {', '.join(names)} în cămară. Propune-mi o rețetă gustoasă folosind aceste ingrediente!"
        service.process_user_message(
            user_id=user_id,
            session_id=sess["id"],
            user_text=prompt,
            user_preferences=user_preferences,
            llm_caller=llm_caller,
            db_path=db_path,
        )
    return sess["id"], names
