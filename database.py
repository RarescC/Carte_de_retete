"""
Carte de Rețete — Consolidated Database & Data Models Module.
Contains:
  1. Data Models & Recipe Validation (RecipeDraftV2, IngredientItem, RecipeStep, DraftDiff, UserData)
  2. SQLite Schema & Idempotent Migrations (init_db, seed_default_recipes)
  3. Users, Profiles & Device Sessions
  4. Recipes, Search, Reviews, Comments, Likes, Favorites & Forking
  5. Chat-to-Recipe Sessions & Message History
  6. Virtual Pantry, Weekly Meal Plan & Shopping List Persistence

Security-sensitive logic (hashing, email checks, permissions, input sanitization) lives in `security/`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
import json
import os
import re
import sqlite3
from typing import Any
import uuid

from security import (
    can_modify_recipe,
    can_view_recipe,
    get_device_id,
    get_device_name,
    hash_password,
    validate_comment_body,
    validate_profile_update,
    validate_user_email,
    verify_password,
)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "recipes_app.db")
SEED_JSON_PATH = os.path.join(BASE_DIR, "recipes_seed.json")
JAMILA_SEED_JSON_PATH = os.path.join(BASE_DIR, "recipes_jamila_seed.json")

VALID_VISIBILITIES = ("draft", "private", "public")
VALID_MEAL_SLOTS = ("breakfast", "lunch", "dinner", "snack")


# ==============================================================================
# 1. DATA MODELS & VALIDATION
# ==============================================================================


class ChatState:
    EMPTY = "EMPTY"
    BRAINSTORMING = "BRAINSTORMING"
    DRAFTING = "DRAFTING"
    REFINING = "REFINING"
    CLARIFICATION_NEEDED = "CLARIFICATION_NEEDED"
    READY_TO_SAVE = "READY_TO_SAVE"
    SAVED = "SAVED"
    PUBLISHED = "PUBLISHED"
    OFF_TOPIC_REFUSED = "OFF_TOPIC_REFUSED"


UNIT_ALIASES: dict[str, str] = {
    "g": "g",
    "gr": "g",
    "gram": "g",
    "grame": "g",
    "grams": "g",
    "kg": "kg",
    "kilogram": "kg",
    "kilograme": "kg",
    "ml": "ml",
    "l": "l",
    "litru": "l",
    "litri": "l",
    "lingura": "lingură",
    "lingură": "lingură",
    "linguri": "lingură",
    "tbsp": "lingură",
    "lg": "lingură",
    "lingurita": "linguriță",
    "linguriță": "linguriță",
    "lingurite": "linguriță",
    "lingurițe": "linguriță",
    "tsp": "linguriță",
    "cana": "cană",
    "cană": "cană",
    "cani": "cană",
    "căni": "cană",
    "cup": "cană",
    "cups": "cană",
    "buc": "buc",
    "bucata": "buc",
    "bucată": "buc",
    "bucati": "buc",
    "bucăți": "buc",
    "catel": "căței",
    "cățel": "căței",
    "catei": "căței",
    "căței": "căței",
    "felie": "felii",
    "felii": "felii",
    "praf": "praf",
    "legatura": "legătură",
    "legătură": "legătură",
    "conserva": "conservă",
    "conservă": "conservă",
    "foi": "foi",
    "dupa gust": "după gust",
    "după gust": "după gust",
    "to taste": "după gust",
}
_KNOWN_UNITS_SORTED = sorted(UNIT_ALIASES.keys(), key=len, reverse=True)


def normalize_unit(unit: str) -> str:
    clean = re.sub(r"\s+", " ", (unit or "").strip().lower())
    if not clean:
        return ""
    return UNIT_ALIASES.get(clean, clean)


def normalize_ingredient_key(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def extract_duration_seconds_from_text(text: str) -> int | None:
    """Detect duration in seconds from step text (Romanian & English)."""
    if not text:
        return None
    min_match = re.search(
        r"(\d+(?:[\.,]\d+)?)\s*(?:-\s*\d+(?:[\.,]\d+)?)?\s*(?:de\s+)?(?:minute|minut|mins?|minutes?)\b",
        text,
        re.IGNORECASE,
    )
    if min_match:
        minutes_val = float(min_match.group(1).replace(",", "."))
        return max(1, int(round(minutes_val * 60)))

    sec_match = re.search(
        r"(\d+)\s*(?:-\s*\d+)?\s*(?:de\s+)?(?:secunde|secunda|secs?|seconds?)\b",
        text,
        re.IGNORECASE,
    )
    if sec_match:
        return max(1, int(sec_match.group(1)))
    return None


def extract_temperature_c_from_text(text: str) -> int | None:
    if not text:
        return None
    match = re.search(r"(\d{2,3})\s*(?:°\s*C|grade\b|celsius\b)", text, re.IGNORECASE)
    return int(match.group(1)) if match else None


@dataclass
class IngredientItem:
    name: str
    quantity: float | None = None
    unit: str = ""
    notes: str = ""
    normalized_name: str = ""

    def __post_init__(self) -> None:
        self.name = re.sub(r"\s+", " ", (self.name or "").strip())
        self.unit = (self.unit or "").strip()
        self.notes = (self.notes or "").strip()
        if not self.normalized_name:
            self.normalized_name = normalize_ingredient_key(self.name)

    def format_display(self) -> str:
        qty_str = ""
        if self.quantity is not None:
            qty_str = str(int(self.quantity)) if float(self.quantity).is_integer() else f"{self.quantity:.2f}".rstrip("0").rstrip(".")
        base = " ".join(p for p in (qty_str, self.unit, self.name) if p)
        return f"{base} ({self.notes})" if self.notes else base

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "quantity": self.quantity,
            "unit": self.unit,
            "notes": self.notes,
            "normalized_name": self.normalized_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str) -> "IngredientItem":
        if isinstance(data, str):
            return cls(name=data.strip())
        qty = data.get("quantity")
        try:
            qty_val = float(qty) if qty not in ("", None) else None
        except (TypeError, ValueError):
            qty_val = None
        return cls(
            name=str(data.get("name", "")).strip(),
            quantity=qty_val,
            unit=str(data.get("unit", "") or "").strip(),
            notes=str(data.get("notes", "") or "").strip(),
            normalized_name=str(data.get("normalized_name", "") or "").strip(),
        )


@dataclass
class RecipeStep:
    step_number: int
    instruction: str
    duration_sec: int | None = None
    temperature_c: int | None = None
    appliance: str | None = None

    def __post_init__(self) -> None:
        self.instruction = (self.instruction or "").strip()
        if self.duration_sec is None and self.instruction:
            self.duration_sec = extract_duration_seconds_from_text(self.instruction)
        if self.temperature_c is None and self.instruction:
            self.temperature_c = extract_temperature_c_from_text(self.instruction)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_number": self.step_number,
            "instruction": self.instruction,
            "duration_sec": self.duration_sec,
            "temperature_c": self.temperature_c,
            "appliance": self.appliance,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str, default_number: int = 1) -> "RecipeStep":
        if isinstance(data, str):
            clean = re.sub(r"^\d+[\.\)]\s*", "", data.strip())
            return cls(step_number=default_number, instruction=clean)
        try:
            step_num = int(data.get("step_number", default_number))
        except (TypeError, ValueError):
            step_num = default_number
        dur = data.get("duration_sec")
        try:
            dur_val = int(dur) if dur not in ("", None) else None
        except (TypeError, ValueError):
            dur_val = None
        temp = data.get("temperature_c")
        try:
            temp_val = int(temp) if temp not in ("", None) else None
        except (TypeError, ValueError):
            temp_val = None
        app = data.get("appliance")
        return cls(
            step_number=step_num,
            instruction=str(data.get("instruction", "") or "").strip(),
            duration_sec=dur_val,
            temperature_c=temp_val,
            appliance=str(app).strip() if app else None,
        )


@dataclass
class RecipeDraftV2:
    title: str
    summary: str = ""
    servings: int = 2
    prep_time_min: int = 0
    cook_time_min: int = 0
    calories_per_serving: int = 0
    appliance: str = "Plită"
    ingredients: list[IngredientItem] = field(default_factory=list)
    steps: list[RecipeStep] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    dietary_flags: list[str] = field(default_factory=list)
    visibility: str = "draft"
    forked_from_recipe_id: int | None = None
    source_credit: str | None = None
    author_type: str = "user"
    schema_version: int = 2

    def total_time_min(self) -> int:
        total = (self.prep_time_min or 0) + (self.cook_time_min or 0)
        return total if total > 0 else (self.prep_time_min or 0)

    def to_legacy_ingredients_csv(self) -> str:
        return ", ".join(
            item.normalized_name or normalize_ingredient_key(item.name)
            for item in self.ingredients
            if item.name
        )

    def to_legacy_ingredients_display(self) -> list[str]:
        return [item.format_display() for item in self.ingredients if item.name]

    def to_legacy_instructions(self) -> str:
        return "\n".join(f"{idx}. {step.instruction}" for idx, step in enumerate(self.steps, start=1))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "title": self.title,
            "summary": self.summary,
            "servings": self.servings,
            "prep_time_min": self.prep_time_min,
            "cook_time_min": self.cook_time_min,
            "calories_per_serving": self.calories_per_serving,
            "appliance": self.appliance,
            "ingredients": [ing.to_dict() for ing in self.ingredients],
            "steps": [st.to_dict() for st in self.steps],
            "tags": list(self.tags),
            "dietary_flags": list(self.dietary_flags),
            "visibility": self.visibility,
            "forked_from_recipe_id": self.forked_from_recipe_id,
            "source_credit": self.source_credit,
            "author_type": self.author_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecipeDraftV2":
        raw_ingr = data.get("ingredients", [])
        ingredients: list[IngredientItem] = []
        if isinstance(raw_ingr, str):
            for part in raw_ingr.split(","):
                if part.strip():
                    ingredients.append(IngredientItem.from_dict(part.strip()))
        elif isinstance(raw_ingr, list):
            for item in raw_ingr:
                parsed = IngredientItem.from_dict(item)
                if parsed.name:
                    ingredients.append(parsed)

        raw_steps = data.get("steps", [])
        steps: list[RecipeStep] = []
        if isinstance(raw_steps, list) and raw_steps:
            for idx, st in enumerate(raw_steps, start=1):
                parsed_step = RecipeStep.from_dict(st, default_number=idx)
                if parsed_step.instruction:
                    parsed_step.step_number = len(steps) + 1
                    steps.append(parsed_step)
        elif data.get("instructions"):
            for idx, line in enumerate(str(data["instructions"]).splitlines(), start=1):
                if line.strip():
                    parsed_step = RecipeStep.from_dict(line.strip(), default_number=idx)
                    if parsed_step.instruction:
                        parsed_step.step_number = len(steps) + 1
                        steps.append(parsed_step)

        def _to_int(val: Any, default: int = 0) -> int:
            try:
                return int(val) if val not in ("", None) else default
            except (TypeError, ValueError):
                return default

        vis = str(data.get("visibility") or "").strip().lower()
        if vis not in VALID_VISIBILITIES:
            vis = ("public" if data["is_public"] else "private") if "is_public" in data else "draft"

        fork_id = data.get("forked_from_recipe_id")
        try:
            fork_id_val = int(fork_id) if fork_id is not None else None
        except (TypeError, ValueError):
            fork_id_val = None

        raw_credit = data.get("source_credit")
        source_credit = str(raw_credit).strip() if raw_credit is not None and str(raw_credit).strip() else None
        raw_author_type = str(data.get("author_type") or "user").strip().lower()
        author_type = raw_author_type if raw_author_type in ("user", "system_curated") else "user"

        return cls(
            title=str(data.get("title", "") or "").strip(),
            summary=str(data.get("summary", "") or "").strip(),
            servings=max(1, _to_int(data.get("servings", 2), 2)),
            prep_time_min=max(0, _to_int(data.get("prep_time_min", data.get("prep_time", 0)), 0)),
            cook_time_min=max(0, _to_int(data.get("cook_time_min", 0), 0)),
            calories_per_serving=max(0, _to_int(data.get("calories_per_serving", data.get("calories", 0)), 0)),
            appliance=str(data.get("appliance", "Plită") or "Plită").strip() or "Plită",
            ingredients=ingredients,
            steps=steps,
            tags=list(dict.fromkeys(str(t).strip().lower() for t in (data.get("tags") or []) if str(t).strip())),
            dietary_flags=list(dict.fromkeys(str(d).strip().lower() for d in (data.get("dietary_flags") or []) if str(d).strip())),
            visibility=vis,
            forked_from_recipe_id=fork_id_val,
            source_credit=source_credit,
            author_type=author_type,
        )

    @classmethod
    def from_legacy_recipe(cls, recipe: dict[str, Any]) -> "RecipeDraftV2":
        if recipe.get("recipe_json"):
            try:
                loaded = json.loads(recipe["recipe_json"]) if isinstance(recipe["recipe_json"], str) else recipe["recipe_json"]
                if isinstance(loaded, dict) and loaded.get("title"):
                    draft = cls.from_dict(loaded)
                    if recipe.get("visibility") in VALID_VISIBILITIES:
                        draft.visibility = recipe["visibility"]
                    if recipe.get("source_credit"):
                        draft.source_credit = recipe["source_credit"]
                    if recipe.get("author_type") in ("user", "system_curated"):
                        draft.author_type = recipe["author_type"]
                    return draft
            except Exception:
                pass
        return cls.from_dict(recipe)


@dataclass
class DraftDiff:
    metadata_changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    added_ingredients: list[str] = field(default_factory=list)
    removed_ingredients: list[str] = field(default_factory=list)
    modified_ingredients: list[tuple[str, str]] = field(default_factory=list)
    added_steps: list[str] = field(default_factory=list)
    removed_steps: list[str] = field(default_factory=list)
    modified_steps: list[tuple[int, str, str]] = field(default_factory=list)
    added_tags: list[str] = field(default_factory=list)
    removed_tags: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return any([
            self.metadata_changes,
            self.added_ingredients,
            self.removed_ingredients,
            self.modified_ingredients,
            self.added_steps,
            self.removed_steps,
            self.modified_steps,
            self.added_tags,
            self.removed_tags,
        ])

    def summary_lines(self) -> list[str]:
        lines: list[str] = []
        label_map = {
            "title": "Titlu",
            "summary": "Descriere",
            "servings": "Porții",
            "prep_time_min": "Timp pregătire (min)",
            "cook_time_min": "Timp gătire (min)",
            "calories_per_serving": "Calorii/porție",
            "appliance": "Aparat",
        }
        for key, (old_v, new_v) in self.metadata_changes.items():
            lines.append(f"~ {label_map.get(key, key)}: {old_v} → {new_v}")
        for ing in self.added_ingredients:
            lines.append(f"+ Ingredient: {ing}")
        for ing in self.removed_ingredients:
            lines.append(f"- Ingredient: {ing}")
        for old_ing, new_ing in self.modified_ingredients:
            lines.append(f"~ Ingredient: {old_ing} → {new_ing}")
        for st in self.added_steps:
            lines.append(f"+ Pas: {st}")
        for st in self.removed_steps:
            lines.append(f"- Pas: {st}")
        for num, old_st, new_st in self.modified_steps:
            lines.append(f"~ Pasul {num}: {old_st} → {new_st}")
        for tag in self.added_tags:
            lines.append(f"+ Tag: #{tag}")
        for tag in self.removed_tags:
            lines.append(f"- Tag: #{tag}")
        return lines

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "DraftDiff":
        if not data:
            return cls()
        return cls(
            metadata_changes={k: tuple(v) for k, v in (data.get("metadata_changes") or {}).items()},
            added_ingredients=list(data.get("added_ingredients") or []),
            removed_ingredients=list(data.get("removed_ingredients") or []),
            modified_ingredients=[tuple(x) for x in (data.get("modified_ingredients") or [])],
            added_steps=list(data.get("added_steps") or []),
            removed_steps=list(data.get("removed_steps") or []),
            modified_steps=[tuple(x) for x in (data.get("modified_steps") or [])],
            added_tags=list(data.get("added_tags") or []),
            removed_tags=list(data.get("removed_tags") or []),
        )


@dataclass
class ChatTurnResult:
    session_id: str
    state: str
    intent: str
    assistant_message: str
    should_update_draft: bool = False
    draft: RecipeDraftV2 | None = None
    diff: DraftDiff | None = None
    open_questions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    used_fallback: bool = False
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "state": self.state,
            "intent": self.intent,
            "assistant_message": self.assistant_message,
            "should_update_draft": self.should_update_draft,
            "draft": self.draft.to_dict() if self.draft else None,
            "diff": self.diff.to_dict() if self.diff else None,
            "open_questions": list(self.open_questions),
            "warnings": list(self.warnings),
            "used_fallback": self.used_fallback,
            "error_detail": self.error_detail,
        }


class UserData(dict):
    def __iter__(self):
        yield self["id"]
        yield self["email"]
        yield self["onboarding_completed"]
        yield self["preferences_json"]

    def __getitem__(self, item):
        if isinstance(item, int):
            return [self["id"], self["email"], self["onboarding_completed"], self["preferences_json"]][item]
        return super().__getitem__(item)

    def __getattr__(self, item):
        if item in self:
            return self[item]
        raise AttributeError(f"'UserData' object has no attribute '{item}'")


def parse_ingredient_line(raw_line: str) -> IngredientItem:
    """Parse free-text ingredient lines like '320 g paste penne (integrale)' or 'sare după gust'."""
    text = re.sub(r"^[\-\*\•\s]+", "", (raw_line or "").strip())
    notes = ""
    note_match = re.search(r"\(([^)]+)\)\s*$", text)
    if note_match:
        notes = note_match.group(1).strip()
        text = text[: note_match.start()].strip()

    if not text:
        return IngredientItem(name="")

    to_taste_match = re.search(r",?\s*(dup[aă]\s+gust|to\s+taste)\s*$", text, re.IGNORECASE)
    if to_taste_match:
        name = text[: to_taste_match.start()].strip(" ,")
        return IngredientItem(name=name, quantity=None, unit="după gust", notes=notes)

    qty_match = re.match(r"^(\d+\s*/\s*\d+|\d+(?:[\.,]\d+)?)\s*(.*)$", text)
    if not qty_match:
        return IngredientItem(name=text, quantity=None, unit="", notes=notes)

    qty_raw, rest = qty_match.group(1), qty_match.group(2).strip()
    if "/" in qty_raw:
        num, den = qty_raw.split("/", 1)
        qty_val = round(float(num.strip()) / max(1.0, float(den.strip())), 2)
    else:
        qty_val = float(qty_raw.replace(",", "."))

    unit = ""
    name = rest
    lower_rest = rest.lower()
    for candidate in _KNOWN_UNITS_SORTED:
        if re.match(rf"^{re.escape(candidate)}(?:\b|\s|$)", lower_rest):
            unit = normalize_unit(candidate)
            name = rest[len(candidate):].strip()
            if name.lower().startswith("de "):
                name = name[3:].strip()
            break

    if not name:
        name = rest

    return IngredientItem(
        name=name,
        quantity=qty_val,
        unit=unit,
        notes=notes,
        normalized_name=normalize_ingredient_key(name),
    )


def validate_and_normalize_recipe_draft(
    raw_data: dict[str, Any] | RecipeDraftV2,
    require_publishable: bool = False,
) -> tuple[bool, RecipeDraftV2 | None, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if isinstance(raw_data, RecipeDraftV2):
        draft = RecipeDraftV2.from_dict(raw_data.to_dict())
    elif isinstance(raw_data, dict):
        draft = RecipeDraftV2.from_dict(raw_data)
    else:
        return False, None, ["Format invalid pentru rețetă."], []

    if len(draft.title) < 3 or len(draft.title) > 120:
        errors.append("Titlul rețetei trebuie să aibă între 3 și 120 de caractere.")
    if draft.servings < 1 or draft.servings > 50:
        errors.append("Numărul de porții trebuie să fie între 1 și 50.")
    if draft.prep_time_min < 0 or draft.cook_time_min < 0 or draft.calories_per_serving < 0:
        errors.append("Timpii și caloriile nu pot fi negative.")
    if draft.visibility not in VALID_VISIBILITIES:
        draft.visibility = "draft"

    normalized_ingredients: list[IngredientItem] = []
    seen_ing_keys: set[tuple[str, str, str]] = set()
    missing_qty_count = 0

    for item in draft.ingredients:
        if not item.name:
            continue
        unit_norm = normalize_unit(item.unit)
        qty = item.quantity
        if qty is not None and qty <= 0:
            qty = None
        if qty is None and unit_norm != "după gust":
            missing_qty_count += 1
        norm_item = IngredientItem(
            name=item.name,
            quantity=round(qty, 2) if qty is not None else None,
            unit=unit_norm,
            notes=item.notes,
            normalized_name=normalize_ingredient_key(item.name),
        )
        dedup_key = (norm_item.normalized_name, norm_item.unit, norm_item.notes.lower())
        if dedup_key not in seen_ing_keys:
            seen_ing_keys.add(dedup_key)
            normalized_ingredients.append(norm_item)

    if not normalized_ingredients:
        errors.append("Rețeta trebuie să conțină cel puțin un ingredient.")
    elif require_publishable and len(normalized_ingredients) < 2:
        warnings.append("Rețeta are un singur ingredient; verifică dacă lista este completă.")

    if missing_qty_count > 0:
        warnings.append(f"{missing_qty_count} ingredient(e) nu au cantitate exactă (ex: poți specifica grame/bucăți).")

    normalized_steps: list[RecipeStep] = []
    for st in draft.steps:
        clean_instr = re.sub(r"^\d+[\.\)]\s*", "", (st.instruction or "").strip())
        if len(clean_instr) < 3:
            continue
        normalized_steps.append(
            RecipeStep(
                step_number=len(normalized_steps) + 1,
                instruction=clean_instr,
                duration_sec=st.duration_sec,
                temperature_c=st.temperature_c,
                appliance=st.appliance,
            )
        )

    if not normalized_steps:
        errors.append("Rețeta trebuie să conțină cel puțin un pas de preparare.")

    if require_publishable and not draft.summary:
        draft.summary = f"{draft.title} ({draft.appliance}, {draft.total_time_min()} min)"

    draft.ingredients = normalized_ingredients
    draft.steps = normalized_steps
    draft.tags = list(dict.fromkeys(t.strip().lower() for t in draft.tags if t.strip()))[:10]
    draft.dietary_flags = list(dict.fromkeys(d.strip().lower() for d in draft.dietary_flags if d.strip()))[:10]

    if errors:
        return False, None, errors, warnings
    return True, draft, [], warnings


# ==============================================================================
# 2. SQLITE CONNECTION, SCHEMA & IDEMPOTENT MIGRATIONS
# ==============================================================================


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    target = db_path or DB_PATH
    conn = sqlite3.connect(target)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def format_stars(rating: float | None) -> str:
    if not rating or rating <= 0:
        return "☆☆☆☆☆ (Fără recenzii)"
    full_stars = int(round(rating))
    return "★" * full_stars + "☆" * (5 - full_stars) + f" ({rating})"


def _table_columns(cursor: sqlite3.Cursor, table_name: str) -> set[str]:
    cursor.execute(f"PRAGMA table_info({table_name})")
    return {row[1] for row in cursor.fetchall()}


def _slugify_username(raw: str) -> str:
    base = re.sub(r"[^a-z0-9_.-]", "_", (raw or "user").lower()).strip("._-")
    return base[:24] if len(base) >= 3 else f"chef_{base or 'user'}"


def _backfill_users_profiles(cursor: sqlite3.Cursor) -> None:
    cursor.execute("SELECT id, email, username, display_name FROM users")
    rows = cursor.fetchall()
    used_usernames: set[str] = {r[2].lower() for r in rows if r[2]}
    for user_id, email, username, display_name in rows:
        local = (email or f"user{user_id}").split("@")[0]
        new_username = username
        if not new_username:
            candidate = _slugify_username(local)
            if candidate in used_usernames:
                candidate = f"{candidate[:20]}_{user_id}"
            used_usernames.add(candidate)
            new_username = candidate
        new_display = display_name or local
        if new_username != username or new_display != display_name:
            cursor.execute("UPDATE users SET username = ?, display_name = ? WHERE id = ?", (new_username, new_display, user_id))


def _sync_recipe_children(cursor: sqlite3.Cursor, recipe_id: int, draft: RecipeDraftV2) -> None:
    cursor.execute("DELETE FROM recipe_ingredients WHERE recipe_id = ?", (recipe_id,))
    for idx, ing in enumerate(draft.ingredients, start=1):
        cursor.execute(
            "INSERT INTO recipe_ingredients (recipe_id, position, name, quantity, unit, notes, normalized_name) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (recipe_id, idx, ing.name, ing.quantity, ing.unit, ing.notes, ing.normalized_name),
        )
    cursor.execute("DELETE FROM recipe_steps WHERE recipe_id = ?", (recipe_id,))
    for st in draft.steps:
        cursor.execute(
            "INSERT INTO recipe_steps (recipe_id, step_number, instruction, duration_sec, temperature_c, appliance) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (recipe_id, st.step_number, st.instruction, st.duration_sec, st.temperature_c, st.appliance),
        )
    cursor.execute("DELETE FROM recipe_tags WHERE recipe_id = ?", (recipe_id,))
    for tag in draft.tags:
        cursor.execute("INSERT OR IGNORE INTO recipe_tags (recipe_id, tag) VALUES (?, ?)", (recipe_id, tag))


def _backfill_recipes_v2(cursor: sqlite3.Cursor) -> None:
    cursor.execute(
        "SELECT id, title, ingredients, instructions, prep_time, calories, appliance, is_public, "
        "visibility, recipe_json, cook_time_min, servings, summary FROM recipes"
    )
    for row in cursor.fetchall():
        rid, title, ingr, instr, prep_time, calories, appliance, is_public, visibility, recipe_json, cook_time_min, servings, summary = row
        vis = visibility if visibility in VALID_VISIBILITIES else ("public" if is_public else "private")
        if not recipe_json:
            draft = RecipeDraftV2.from_dict(
                {
                    "title": title,
                    "summary": summary or "",
                    "servings": servings or 2,
                    "prep_time_min": prep_time or 0,
                    "cook_time_min": cook_time_min or 0,
                    "calories_per_serving": calories or 0,
                    "appliance": appliance or "Plită",
                    "ingredients": ingr or "",
                    "instructions": instr or "",
                    "visibility": vis,
                }
            )
            cursor.execute(
                "UPDATE recipes SET visibility = ?, servings = ?, recipe_json = ? WHERE id = ?",
                (vis, draft.servings, json.dumps(draft.to_dict(), ensure_ascii=False), rid),
            )
            _sync_recipe_children(cursor, rid, draft)
        else:
            cursor.execute("SELECT COUNT(*) FROM recipe_ingredients WHERE recipe_id = ?", (rid,))
            if cursor.fetchone()[0] == 0:
                _sync_recipe_children(cursor, rid, RecipeDraftV2.from_dict(json.loads(recipe_json)))


def _migrate_legacy_ai_chat(cursor: sqlite3.Cursor) -> None:
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ai_chat_messages'")
    if not cursor.fetchone():
        return
    cursor.execute("SELECT COUNT(*) FROM chat_messages")
    if cursor.fetchone()[0] > 0:
        return
    cursor.execute("SELECT user_id, role, text, image_path, created_at FROM ai_chat_messages ORDER BY id ASC")
    rows = cursor.fetchall()
    if not rows:
        return
    user_sessions: dict[int, str] = {}
    for user_id, role, text, image_path, created_at in rows:
        if user_id not in user_sessions:
            sid = f"legacy-{user_id}-{uuid.uuid4().hex[:8]}"
            user_sessions[user_id] = sid
            cursor.execute(
                "INSERT INTO chat_sessions (id, user_id, title, state, draft_json) VALUES (?, ?, ?, ?, ?)",
                (sid, user_id, "Conversație anterioară Chef AI", "BRAINSTORMING", "{}"),
            )
        norm_role = role if role in ("user", "assistant", "system") else "assistant"
        cursor.execute(
            "INSERT INTO chat_messages (session_id, user_id, role, text, image_path, created_at) "
            "VALUES (?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))",
            (user_sessions[user_id], user_id, norm_role, text, image_path, created_at),
        )


def init_db(db_path: str | None = None, seed: bool = True) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "email TEXT UNIQUE NOT NULL, "
            "password_hash TEXT NOT NULL, "
            "onboarding_completed INTEGER DEFAULT 0, "
            "preferences_json TEXT DEFAULT '{}')"
        )
        ucols = _table_columns(cursor, "users")
        for col_def in (
            ("username", "TEXT"),
            ("display_name", "TEXT"),
            ("bio", "TEXT DEFAULT ''"),
            ("avatar_color", "TEXT DEFAULT '#3B8ED0'"),
            ("created_at", "TIMESTAMP"),
        ):
            if col_def[0] not in ucols:
                cursor.execute(f"ALTER TABLE users ADD COLUMN {col_def[0]} {col_def[1]}")
                if col_def[0] == "created_at":
                    cursor.execute("UPDATE users SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")
        cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username)")

        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipes ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, "
            "ingredients TEXT NOT NULL, "
            "instructions TEXT NOT NULL, "
            "prep_time INTEGER, "
            "calories INTEGER, "
            "appliance TEXT, "
            "created_by_user_id INTEGER, "
            "is_public INTEGER DEFAULT 1)"
        )
        rcols = _table_columns(cursor, "recipes")
        for col_name, col_type in (
            ("is_public", "INTEGER DEFAULT 1"),
            ("summary", "TEXT DEFAULT ''"),
            ("servings", "INTEGER DEFAULT 2"),
            ("cook_time_min", "INTEGER DEFAULT 0"),
            ("visibility", "TEXT DEFAULT 'public'"),
            ("forked_from_recipe_id", "INTEGER"),
            ("source_chat_session_id", "TEXT"),
            ("dietary_flags_json", "TEXT DEFAULT '[]'"),
            ("recipe_json", "TEXT"),
            ("created_at", "TIMESTAMP"),
            ("updated_at", "TIMESTAMP"),
            ("source_credit", "TEXT DEFAULT NULL"),
            ("author_type", "TEXT NOT NULL DEFAULT 'user'"),
        ):
            if col_name not in rcols:
                cursor.execute(f"ALTER TABLE recipes ADD COLUMN {col_name} {col_type}")
                if col_name == "is_public":
                    cursor.execute("UPDATE recipes SET is_public = 1 WHERE is_public IS NULL")
                elif col_name == "visibility":
                    cursor.execute("UPDATE recipes SET visibility = CASE WHEN is_public = 1 THEN 'public' ELSE 'private' END")
                elif col_name == "author_type":
                    cursor.execute("UPDATE recipes SET author_type = 'system_curated' WHERE created_by_user_id IS NULL")
                elif col_name in ("created_at", "updated_at"):
                    cursor.execute(f"UPDATE recipes SET {col_name} = CURRENT_TIMESTAMP WHERE {col_name} IS NULL")

        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipe_ingredients ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id INTEGER NOT NULL, position INTEGER NOT NULL, "
            "name TEXT NOT NULL, quantity REAL, unit TEXT DEFAULT '', notes TEXT DEFAULT '', normalized_name TEXT NOT NULL, "
            "FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipe_steps ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id INTEGER NOT NULL, step_number INTEGER NOT NULL, "
            "instruction TEXT NOT NULL, duration_sec INTEGER, temperature_c INTEGER, appliance TEXT, "
            "FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipe_tags ("
            "recipe_id INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY (recipe_id, tag), "
            "FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS reviews ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, recipe_id INTEGER NOT NULL, "
            "rating INTEGER NOT NULL CHECK(rating >= 1 AND rating <= 5), comment TEXT, "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, recipe_id))"
        )
        cursor.execute("CREATE TABLE IF NOT EXISTS favorites (user_id INTEGER, recipe_id INTEGER, PRIMARY KEY (user_id, recipe_id))")
        if "created_at" not in _table_columns(cursor, "favorites"):
            cursor.execute("ALTER TABLE favorites ADD COLUMN created_at TIMESTAMP")
            cursor.execute("UPDATE favorites SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")

        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipe_likes ("
            "user_id INTEGER NOT NULL, recipe_id INTEGER NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY (user_id, recipe_id), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE, "
            "FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS recipe_comments ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, recipe_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
            "parent_comment_id INTEGER, body TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE, "
            "FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
        )
        cursor.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS ai_chat_messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, role TEXT NOT NULL, "
            "text TEXT NOT NULL, image_path TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS chat_sessions ("
            "id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL DEFAULT 'Rețetă nouă cu Chef AI', "
            "state TEXT NOT NULL DEFAULT 'EMPTY', source_recipe_id INTEGER, target_recipe_id INTEGER, "
            "draft_json TEXT NOT NULL DEFAULT '{}', last_diff_json TEXT DEFAULT '{}', "
            "open_questions_json TEXT DEFAULT '[]', warnings_json TEXT DEFAULT '[]', "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS chat_messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, user_id INTEGER NOT NULL, "
            "role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')), text TEXT NOT NULL, "
            "image_path TEXT, draft_snapshot_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "FOREIGN KEY(session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS device_sessions ("
            "device_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, device_name TEXT, "
            "last_login TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS pantry_items ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL, "
            "normalized_name TEXT NOT NULL, quantity REAL, unit TEXT DEFAULT '', category TEXT DEFAULT 'Altele', "
            "expires_on TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
            "FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS meal_plan_entries ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, week_start TEXT NOT NULL, "
            "day_of_week INTEGER NOT NULL CHECK(day_of_week >= 0 AND day_of_week <= 6), "
            "meal_slot TEXT NOT NULL CHECK(meal_slot IN ('breakfast', 'lunch', 'dinner', 'snack')), "
            "recipe_id INTEGER NOT NULL, servings_planned INTEGER NOT NULL DEFAULT 1, notes TEXT DEFAULT '', "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE, "
            "FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)"
        )
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS shopping_list_items ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, week_start TEXT NOT NULL, "
            "name TEXT NOT NULL, normalized_name TEXT NOT NULL, quantity REAL, unit TEXT DEFAULT '', "
            "category TEXT DEFAULT 'Altele', is_checked INTEGER DEFAULT 0, is_manual INTEGER DEFAULT 0, "
            "source_recipes_json TEXT DEFAULT '[]', FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
        )

        _backfill_users_profiles(cursor)
        _backfill_recipes_v2(cursor)
        _migrate_legacy_ai_chat(cursor)
        conn.commit()
    finally:
        conn.close()

    if seed:
        seed_default_recipes(db_path=db_path)


def seed_default_recipes(json_path: str | None = None, db_path: str | None = None) -> tuple[int, str]:
    target_json = json_path or SEED_JSON_PATH
    if not os.path.exists(target_json):
        return 0, "Seed file missing"
    return import_recipes_from_json(target_json, user_id=None, default_is_public=1, db_path=db_path)


def seed_jamila_catalog(json_path: str | None = None, db_path: str | None = None) -> tuple[int, str]:
    """
    Fast, idempotent single-transaction loader for the curated Jamila Cuisine JSON catalog.
    Skipped automatically when curated Jamila recipes are already present in the target DB.
    """
    target_json = json_path or JAMILA_SEED_JSON_PATH
    if not os.path.exists(target_json):
        return 0, "Jamila seed file missing"

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM recipes WHERE source_credit = 'Jamila Cuisine'")
        if (cursor.fetchone()[0] or 0) > 0:
            return 0, "Catalogul Jamila Cuisine este deja populat"

        try:
            with open(target_json, "r", encoding="utf-8") as f:
                recipes_list = json.load(f)
        except Exception as e:
            return 0, f"Eroare la citirea JSON: {e}"
        if not isinstance(recipes_list, list):
            return 0, "Format invalid: JSON-ul trebuie să conțină o listă."

        cursor.execute("SELECT LOWER(title) FROM recipes WHERE visibility = 'public' OR author_type = 'system_curated'")
        existing_titles = {row[0] for row in cursor.fetchall()}

        inserted_count = 0
        for item in recipes_list:
            if not isinstance(item, dict):
                continue
            payload = dict(item)
            payload["visibility"] = "public"
            payload["source_credit"] = payload.get("source_credit") or "Jamila Cuisine"
            payload["author_type"] = "system_curated"
            ok, norm_draft, _errs, _warn = validate_and_normalize_recipe_draft(payload, require_publishable=True)
            if not ok or norm_draft is None:
                continue
            low_title = norm_draft.title.strip().lower()
            if not low_title or low_title in existing_titles:
                continue

            cursor.execute(
                "INSERT INTO recipes ("
                "title, ingredients, instructions, prep_time, calories, appliance, created_by_user_id, is_public, "
                "summary, servings, cook_time_min, visibility, forked_from_recipe_id, source_chat_session_id, "
                "dietary_flags_json, recipe_json, source_credit, author_type, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (
                    norm_draft.title,
                    norm_draft.to_legacy_ingredients_csv(),
                    norm_draft.to_legacy_instructions(),
                    norm_draft.prep_time_min,
                    norm_draft.calories_per_serving,
                    norm_draft.appliance,
                    None,
                    1,
                    norm_draft.summary,
                    norm_draft.servings,
                    norm_draft.cook_time_min,
                    "public",
                    None,
                    None,
                    json.dumps(norm_draft.dietary_flags, ensure_ascii=False),
                    json.dumps(norm_draft.to_dict(), ensure_ascii=False),
                    norm_draft.source_credit,
                    "system_curated",
                ),
            )
            recipe_id = int(cursor.lastrowid)
            _sync_recipe_children(cursor, recipe_id, norm_draft)
            existing_titles.add(low_title)
            inserted_count += 1

        conn.commit()
        return inserted_count, "Succes"
    finally:
        conn.close()


def get_setting(key: str, default: Any = None, db_path: str | None = None) -> Any:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row else default
    finally:
        conn.close()


def set_setting(key: str, value: Any, db_path: str | None = None) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value) if value is not None else ""),
        )
        conn.commit()
    finally:
        conn.close()


# ==============================================================================
# 3. USERS, PROFILES & DEVICE SESSIONS
# ==============================================================================


def _row_to_user(row: tuple[Any, ...]) -> UserData:
    return UserData(
        {
            "id": row[0],
            "email": row[1],
            "onboarding_completed": row[2],
            "preferences_json": row[3] or "{}",
            "username": row[4] or (row[1].split("@")[0] if row[1] else f"user_{row[0]}"),
            "display_name": row[5] or (row[1].split("@")[0] if row[1] else f"Chef {row[0]}"),
            "bio": row[6] or "",
            "avatar_color": row[7] or "#3B8ED0",
            "created_at": row[8] if len(row) > 8 else None,
        }
    )


def _generate_unique_username(cursor: sqlite3.Cursor, base_name: str) -> str:
    slug = _slugify_username(base_name)
    candidate = slug
    suffix = 1
    while True:
        cursor.execute("SELECT 1 FROM users WHERE LOWER(username) = ?", (candidate,))
        if not cursor.fetchone():
            return candidate
        suffix += 1
        candidate = f"{slug[:20]}_{suffix}"


def register_user(
    email: str,
    password: str,
    display_name: str | None = None,
    username: str | None = None,
    db_path: str | None = None,
) -> tuple[bool, UserData | str]:
    if not password:
        return False, "Parola nu poate fi goală."
    is_valid, email_or_error = validate_user_email(email)
    if not is_valid:
        return False, email_or_error
    normalized_email = email_or_error
    password_hash = hash_password(password)

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        local_part = normalized_email.split("@")[0]
        final_display = (display_name or local_part).strip()[:50] or local_part
        final_username = _generate_unique_username(cursor, username or local_part)
        cursor.execute(
            "INSERT INTO users (email, password_hash, onboarding_completed, preferences_json, username, display_name, bio, avatar_color) "
            "VALUES (?, ?, 0, '{}', ?, ?, '', '#3B8ED0')",
            (normalized_email, password_hash, final_username, final_display),
        )
        conn.commit()
        user = get_user_by_id(cursor.lastrowid, db_path=db_path)
        return True, user  # type: ignore[return-value]
    except sqlite3.IntegrityError:
        return False, "Un cont cu această adresă de email există deja."
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def authenticate_user(email: str, password: str, db_path: str | None = None) -> UserData | None:
    if not email or not password:
        return None
    normalized_input = email.strip().lower()
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, email, password_hash, onboarding_completed, preferences_json, "
            "username, display_name, bio, avatar_color, created_at "
            "FROM users WHERE LOWER(email) = ? OR LOWER(username) = ?",
            (normalized_input, normalized_input),
        )
        row = cursor.fetchone()
        if not row or not verify_password(password, row[2]):
            return None
        return _row_to_user((row[0], row[1], row[3], row[4], row[5], row[6], row[7], row[8], row[9]))
    finally:
        conn.close()


def save_preferences(user_id: int, preferences_dict: dict[str, Any], db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET preferences_json = ?, onboarding_completed = 1 WHERE id = ?",
            (json.dumps(preferences_dict, ensure_ascii=False), user_id),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def get_user_by_id(user_id: int, db_path: str | None = None) -> UserData | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, email, onboarding_completed, preferences_json, username, display_name, bio, avatar_color, created_at "
            "FROM users WHERE id = ?",
            (user_id,),
        )
        row = cursor.fetchone()
        return _row_to_user(row) if row else None
    finally:
        conn.close()


def update_user_profile(
    user_id: int,
    display_name: str,
    username: str,
    bio: str,
    avatar_color: str | None = None,
    db_path: str | None = None,
) -> tuple[bool, UserData | str]:
    ok, validated = validate_profile_update(display_name, username, bio)
    if not ok:
        return False, validated  # type: ignore[return-value]

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE LOWER(username) = ? AND id != ?", (validated["username"], user_id))  # type: ignore[index]
        if cursor.fetchone():
            return False, "Acest username este deja folosit de alt utilizator."

        if avatar_color:
            cursor.execute(
                "UPDATE users SET display_name = ?, username = ?, bio = ?, avatar_color = ? WHERE id = ?",
                (validated["display_name"], validated["username"], validated["bio"], avatar_color, user_id),  # type: ignore[index]
            )
        else:
            cursor.execute(
                "UPDATE users SET display_name = ?, username = ?, bio = ? WHERE id = ?",
                (validated["display_name"], validated["username"], validated["bio"], user_id),  # type: ignore[index]
            )
        conn.commit()
        updated = get_user_by_id(user_id, db_path=db_path)
        return (True, updated) if updated else (False, "Utilizator inexistent.")
    finally:
        conn.close()


def get_public_profile(user_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, display_name, bio, avatar_color, created_at FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            return None
        cursor.execute("SELECT COUNT(*) FROM recipes WHERE created_by_user_id = ? AND visibility = 'public'", (user_id,))
        pub_count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM recipe_likes rl JOIN recipes r ON rl.recipe_id = r.id "
            "WHERE r.created_by_user_id = ? AND r.visibility = 'public'",
            (user_id,),
        )
        likes_received = cursor.fetchone()[0]
        cursor.execute(
            "SELECT ROUND(AVG(rev.rating), 1), COUNT(rev.id) FROM reviews rev JOIN recipes r ON rev.recipe_id = r.id "
            "WHERE r.created_by_user_id = ? AND r.visibility = 'public'",
            (user_id,),
        )
        avg_r, rev_cnt = cursor.fetchone()
        return {
            "id": row[0],
            "username": row[1] or f"user_{row[0]}",
            "display_name": row[2] or row[1] or f"Chef {row[0]}",
            "bio": row[3] or "",
            "avatar_color": row[4] or "#3B8ED0",
            "created_at": row[5],
            "public_recipes_count": pub_count,
            "total_likes_received": likes_received,
            "avg_rating_received": avg_r or 0.0,
            "reviews_received": rev_cnt or 0,
        }
    finally:
        conn.close()


def save_device_session(device_id: str, user_id: int, device_name: str | None = None, db_path: str | None = None) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO device_sessions (device_id, user_id, device_name, last_login) VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(device_id) DO UPDATE SET user_id = excluded.user_id, device_name = excluded.device_name, last_login = CURRENT_TIMESTAMP",
            (device_id, user_id, device_name),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_by_device_session(device_id: str, db_path: str | None = None) -> UserData | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT u.id, u.email, u.onboarding_completed, u.preferences_json, u.username, u.display_name, u.bio, u.avatar_color, u.created_at "
            "FROM device_sessions s JOIN users u ON s.user_id = u.id WHERE s.device_id = ?",
            (device_id,),
        )
        row = cursor.fetchone()
        return _row_to_user(row) if row else None
    finally:
        conn.close()


def clear_device_session(device_id: str, db_path: str | None = None) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM device_sessions WHERE device_id = ?", (device_id,))
        conn.commit()
    finally:
        conn.close()


# ==============================================================================
# 4. RECIPES & COMMUNITY INTERACTIONS
# ==============================================================================


_BASE_RECIPE_SELECT = """
    SELECT
        r.id, r.title, r.ingredients, r.instructions, r.prep_time, r.calories, r.appliance,
        r.created_by_user_id, r.is_public, r.summary, r.servings, r.cook_time_min, r.visibility,
        r.forked_from_recipe_id, r.source_chat_session_id, r.dietary_flags_json, r.recipe_json,
        r.created_at, r.updated_at, r.source_credit, r.author_type,
        u.username, u.display_name, u.avatar_color,
        CASE WHEN f_check.recipe_id IS NOT NULL THEN 1 ELSE 0 END AS is_favorite,
        CASE WHEN l_check.recipe_id IS NOT NULL THEN 1 ELSE 0 END AS is_liked,
        COALESCE(lc.cnt, 0) AS likes_count,
        COALESCE(rv.avg_rating, 0) AS avg_rating,
        COALESCE(rv.review_count, 0) AS review_count,
        COALESCE(cm.comment_count, 0) AS comment_count,
        parent_r.title AS forked_from_title
    FROM recipes r
    LEFT JOIN users u ON r.created_by_user_id = u.id
    LEFT JOIN recipes parent_r ON r.forked_from_recipe_id = parent_r.id
    LEFT JOIN favorites f_check ON r.id = f_check.recipe_id AND f_check.user_id = ?
    LEFT JOIN recipe_likes l_check ON r.id = l_check.recipe_id AND l_check.user_id = ?
    LEFT JOIN (SELECT recipe_id, COUNT(*) AS cnt FROM recipe_likes GROUP BY recipe_id) lc ON r.id = lc.recipe_id
    LEFT JOIN (SELECT recipe_id, ROUND(AVG(rating), 1) AS avg_rating, COUNT(*) AS review_count FROM reviews GROUP BY recipe_id) rv ON r.id = rv.recipe_id
    LEFT JOIN (SELECT recipe_id, COUNT(*) AS comment_count FROM recipe_comments GROUP BY recipe_id) cm ON r.id = cm.recipe_id
"""


def _fetch_tags_map(cursor: sqlite3.Cursor, recipe_ids: list[int]) -> dict[int, list[str]]:
    if not recipe_ids:
        return {}
    placeholders = ",".join("?" for _ in recipe_ids)
    cursor.execute(f"SELECT recipe_id, tag FROM recipe_tags WHERE recipe_id IN ({placeholders}) ORDER BY tag ASC", recipe_ids)
    tags_map: dict[int, list[str]] = {rid: [] for rid in recipe_ids}
    for rid, tag in cursor.fetchall():
        tags_map.setdefault(rid, []).append(tag)
    return tags_map


def _hydrate_recipe_row(row: tuple[Any, ...], tags: list[str] | None = None) -> dict[str, Any]:
    (
        rid, title, ingredients_csv, instructions, prep_time, calories, appliance,
        created_by_user_id, is_public, summary, servings, cook_time_min, visibility,
        forked_from_id, source_chat_session_id, dietary_flags_json, recipe_json,
        created_at, updated_at, source_credit, author_type,
        author_username, author_display_name, author_avatar_color,
        is_favorite, is_liked, likes_count, avg_rating, review_count, comment_count, forked_from_title,
    ) = row

    vis = visibility if visibility in VALID_VISIBILITIES else ("public" if is_public else "private")
    try:
        dietary_flags = json.loads(dietary_flags_json) if dietary_flags_json else []
    except Exception:
        dietary_flags = []

    draft_dict = None
    if recipe_json:
        try:
            draft_dict = json.loads(recipe_json)
        except Exception:
            draft_dict = None

    if not draft_dict:
        draft_dict = RecipeDraftV2.from_dict(
            {
                "title": title,
                "summary": summary or "",
                "servings": servings or 2,
                "prep_time_min": prep_time or 0,
                "cook_time_min": cook_time_min or 0,
                "calories_per_serving": calories or 0,
                "appliance": appliance or "Plită",
                "ingredients": ingredients_csv or "",
                "instructions": instructions or "",
                "tags": tags or [],
                "dietary_flags": dietary_flags,
                "visibility": vis,
                "forked_from_recipe_id": forked_from_id,
            }
        ).to_dict()

    norm_author_type = author_type if author_type in ("user", "system_curated") else ("system_curated" if created_by_user_id is None else "user")
    clean_credit = str(source_credit).strip() if source_credit and str(source_credit).strip() else None
    author_name = author_display_name or author_username or ("Colecția Clasică" if norm_author_type == "system_curated" else f"Chef #{created_by_user_id}")
    avg_val = float(avg_rating or 0.0)

    return {
        "id": rid,
        "title": title,
        "summary": summary or draft_dict.get("summary", ""),
        "ingredients": ingredients_csv,
        "instructions": instructions,
        "prep_time": prep_time or 0,
        "prep_time_min": prep_time or 0,
        "cook_time_min": cook_time_min or 0,
        "total_time_min": (prep_time or 0) + (cook_time_min or 0),
        "servings": servings or draft_dict.get("servings", 2),
        "calories": calories or 0,
        "calories_per_serving": calories or 0,
        "appliance": appliance or "Plită",
        "created_by_user_id": created_by_user_id,
        "author_type": norm_author_type,
        "source_credit": clean_credit,
        "author_username": author_username or ("colectia_clasica" if norm_author_type == "system_curated" else f"chef_{created_by_user_id}"),
        "author_display_name": author_name,
        "author_avatar_color": author_avatar_color or "#3B8ED0",
        "is_public": vis == "public",
        "visibility": vis,
        "forked_from_recipe_id": forked_from_id,
        "forked_from_title": forked_from_title,
        "source_chat_session_id": source_chat_session_id,
        "tags": tags if tags is not None else list(draft_dict.get("tags") or []),
        "dietary_flags": dietary_flags,
        "recipe_json": draft_dict,
        "structured_ingredients": draft_dict.get("ingredients", []),
        "structured_steps": draft_dict.get("steps", []),
        "is_favorite": bool(is_favorite),
        "is_liked": bool(is_liked),
        "likes_count": int(likes_count or 0),
        "avg_rating": avg_val,
        "review_count": int(review_count or 0),
        "comment_count": int(comment_count or 0),
        "stars": format_stars(avg_val),
        "created_at": created_at,
        "updated_at": updated_at,
    }


def get_recipe_by_id(recipe_id: int, viewer_user_id: int | None = None, db_path: str | None = None) -> dict[str, Any] | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        uid = viewer_user_id or -1
        cursor.execute(f"{_BASE_RECIPE_SELECT} WHERE r.id = ?", (uid, uid, recipe_id))
        row = cursor.fetchone()
        if not row:
            return None
        hydrated = _hydrate_recipe_row(row, _fetch_tags_map(cursor, [row[0]]).get(row[0], []))
        return hydrated if can_view_recipe(hydrated["created_by_user_id"], hydrated["visibility"], viewer_user_id) else None
    finally:
        conn.close()


def search_recipes(
    user_id: int | None,
    ingredient_query: str = "",
    filter_mode: str = "all",
    tag: str = "",
    dietary: str = "",
    appliance: str = "",
    max_time: int | None = None,
    author_id: int | None = None,
    sort_by: str = "newest",
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        uid = user_id if user_id is not None else -1
        params: list[Any] = [uid, uid, uid]
        where_clauses: list[str] = ["(r.visibility = 'public' OR r.created_by_user_id = ?)"]

        if filter_mode == "favorites":
            where_clauses.append("f_check.recipe_id IS NOT NULL")
        elif filter_mode == "my_recipes":
            where_clauses.append("r.created_by_user_id = ?")
            params.append(uid)
        elif filter_mode == "my_drafts":
            where_clauses.append("r.created_by_user_id = ? AND r.visibility = 'draft'")
            params.append(uid)
        elif filter_mode == "private_only":
            where_clauses.append("r.created_by_user_id = ? AND r.visibility IN ('private', 'draft')")
            params.append(uid)
        elif filter_mode in ("public_only", "community"):
            where_clauses.append("r.visibility = 'public'")

        if ingredient_query and ingredient_query.strip():
            clean_q = f"%{ingredient_query.strip().lower()}%"
            where_clauses.append(
                "(LOWER(r.ingredients) LIKE ? OR LOWER(r.title) LIKE ? OR LOWER(r.summary) LIKE ? "
                "OR EXISTS (SELECT 1 FROM recipe_tags rt WHERE rt.recipe_id = r.id AND LOWER(rt.tag) LIKE ?))"
            )
            params.extend([clean_q, clean_q, clean_q, clean_q])

        if tag and tag.strip():
            where_clauses.append("EXISTS (SELECT 1 FROM recipe_tags rt WHERE rt.recipe_id = r.id AND LOWER(rt.tag) = ?)")
            params.append(tag.strip().lower())

        if dietary and dietary.strip():
            where_clauses.append("LOWER(r.dietary_flags_json) LIKE ?")
            params.append(f"%{dietary.strip().lower()}%")

        if appliance and appliance.strip() and appliance.strip().lower() != "toate":
            where_clauses.append("LOWER(r.appliance) LIKE ?")
            params.append(f"%{appliance.strip().lower()}%")

        if max_time is not None and max_time > 0:
            where_clauses.append("(COALESCE(r.prep_time, 0) + COALESCE(r.cook_time_min, 0)) <= ?")
            params.append(int(max_time))

        if author_id is not None:
            where_clauses.append("r.created_by_user_id = ?")
            params.append(int(author_id))

        order_sql = "r.id DESC"
        if sort_by == "top_rated":
            order_sql = "avg_rating DESC, review_count DESC, r.id DESC"
        elif sort_by == "most_liked":
            order_sql = "likes_count DESC, r.id DESC"
        elif sort_by == "fastest":
            order_sql = "(COALESCE(r.prep_time, 0) + COALESCE(r.cook_time_min, 0)) ASC, r.id DESC"

        cursor.execute(f"{_BASE_RECIPE_SELECT} WHERE {' AND '.join(where_clauses)} ORDER BY {order_sql}", params)
        rows = cursor.fetchall()
        tags_map = _fetch_tags_map(cursor, [r[0] for r in rows])
        return [_hydrate_recipe_row(row, tags_map.get(row[0], [])) for row in rows]
    finally:
        conn.close()


def get_recipes(user_id: int, ingredient_query: str = "", filter_mode: str = "all", db_path: str | None = None):
    return search_recipes(user_id=user_id, ingredient_query=ingredient_query, filter_mode=filter_mode, db_path=db_path)


def create_recipe_v2(
    user_id: int | None,
    draft: RecipeDraftV2 | dict[str, Any],
    source_chat_session_id: str | None = None,
    db_path: str | None = None,
) -> tuple[bool, int | list[str]]:
    require_pub = (
        draft.visibility == "public"
        if isinstance(draft, RecipeDraftV2)
        else (str((draft or {}).get("visibility", "")).lower() == "public")
    )
    ok, norm_draft, errors, _ = validate_and_normalize_recipe_draft(draft, require_publishable=require_pub)
    if not ok or norm_draft is None:
        return False, errors

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        is_pub_int = 1 if norm_draft.visibility == "public" else 0
        eff_author_type = "system_curated" if user_id is None else (
            norm_draft.author_type if norm_draft.author_type in ("user", "system_curated") else "user"
        )
        cursor.execute(
            "INSERT INTO recipes ("
            "title, ingredients, instructions, prep_time, calories, appliance, created_by_user_id, is_public, "
            "summary, servings, cook_time_min, visibility, forked_from_recipe_id, source_chat_session_id, "
            "dietary_flags_json, recipe_json, source_credit, author_type, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            (
                norm_draft.title,
                norm_draft.to_legacy_ingredients_csv(),
                norm_draft.to_legacy_instructions(),
                norm_draft.prep_time_min,
                norm_draft.calories_per_serving,
                norm_draft.appliance,
                user_id,
                is_pub_int,
                norm_draft.summary,
                norm_draft.servings,
                norm_draft.cook_time_min,
                norm_draft.visibility,
                norm_draft.forked_from_recipe_id,
                source_chat_session_id,
                json.dumps(norm_draft.dietary_flags, ensure_ascii=False),
                json.dumps(norm_draft.to_dict(), ensure_ascii=False),
                norm_draft.source_credit,
                eff_author_type,
            ),
        )
        recipe_id = int(cursor.lastrowid)
        _sync_recipe_children(cursor, recipe_id, norm_draft)
        conn.commit()
        return True, recipe_id
    finally:
        conn.close()


def update_recipe_v2(
    user_id: int,
    recipe_id: int,
    draft: RecipeDraftV2 | dict[str, Any],
    db_path: str | None = None,
) -> tuple[bool, list[str]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT created_by_user_id FROM recipes WHERE id = ?", (recipe_id,))
        row = cursor.fetchone()
        if not row:
            return False, ["Rețeta nu există."]
        if not can_modify_recipe(row[0], user_id):
            return False, ["Nu ai permisiunea de a edita această rețetă."]
    finally:
        conn.close()

    require_pub = (
        draft.visibility == "public"
        if isinstance(draft, RecipeDraftV2)
        else (str((draft or {}).get("visibility", "")).lower() == "public")
    )
    ok, norm_draft, errors, _ = validate_and_normalize_recipe_draft(draft, require_publishable=require_pub)
    if not ok or norm_draft is None:
        return False, errors

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE recipes SET title = ?, ingredients = ?, instructions = ?, prep_time = ?, calories = ?, appliance = ?, "
            "is_public = ?, summary = ?, servings = ?, cook_time_min = ?, visibility = ?, "
            "dietary_flags_json = ?, recipe_json = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND created_by_user_id = ?",
            (
                norm_draft.title,
                norm_draft.to_legacy_ingredients_csv(),
                norm_draft.to_legacy_instructions(),
                norm_draft.prep_time_min,
                norm_draft.calories_per_serving,
                norm_draft.appliance,
                1 if norm_draft.visibility == "public" else 0,
                norm_draft.summary,
                norm_draft.servings,
                norm_draft.cook_time_min,
                norm_draft.visibility,
                json.dumps(norm_draft.dietary_flags, ensure_ascii=False),
                json.dumps(norm_draft.to_dict(), ensure_ascii=False),
                recipe_id,
                user_id,
            ),
        )
        _sync_recipe_children(cursor, recipe_id, norm_draft)
        conn.commit()
        return True, []
    finally:
        conn.close()


def set_recipe_visibility(user_id: int, recipe_id: int, visibility: str, db_path: str | None = None) -> tuple[bool, str]:
    if visibility not in VALID_VISIBILITIES:
        return False, "Vizibilitate invalidă."
    existing = get_recipe_by_id(recipe_id, viewer_user_id=user_id, db_path=db_path)
    if not existing:
        return False, "Rețeta nu există sau nu ai acces."
    if not can_modify_recipe(existing["created_by_user_id"], user_id):
        return False, "Doar autorul poate modifica vizibilitatea."
    draft = RecipeDraftV2.from_legacy_recipe(existing)
    draft.visibility = visibility
    ok, errors = update_recipe_v2(user_id, recipe_id, draft, db_path=db_path)
    return (True, "Vizibilitate actualizată.") if ok else (False, "; ".join(errors))


def delete_recipe(user_id: int, recipe_id: int, allow_public_owner_delete: bool = True, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        if allow_public_owner_delete:
            cursor.execute("DELETE FROM recipes WHERE id = ? AND created_by_user_id = ?", (recipe_id, user_id))
        else:
            cursor.execute("DELETE FROM recipes WHERE id = ? AND created_by_user_id = ? AND visibility != 'public'", (recipe_id, user_id))
        deleted = cursor.rowcount > 0
        if deleted:
            cursor.execute("DELETE FROM favorites WHERE recipe_id = ?", (recipe_id,))
            cursor.execute("DELETE FROM reviews WHERE recipe_id = ?", (recipe_id,))
            cursor.execute("UPDATE recipes SET forked_from_recipe_id = NULL WHERE forked_from_recipe_id = ?", (recipe_id,))
        conn.commit()
        return deleted
    finally:
        conn.close()


def delete_private_recipe(user_id: int, recipe_id: int, db_path: str | None = None) -> bool:
    return delete_recipe(user_id, recipe_id, allow_public_owner_delete=False, db_path=db_path)


def add_custom_recipe(
    user_id: int,
    title: str,
    ingredients: str,
    instructions: str,
    prep_time: int,
    calories: int,
    appliance: str,
    is_public: int | bool = 0,
    summary: str = "",
    servings: int = 2,
    cook_time_min: int = 0,
    tags: list[str] | None = None,
    dietary_flags: list[str] | None = None,
    visibility: str | None = None,
    db_path: str | None = None,
) -> int:
    vis = visibility if visibility in VALID_VISIBILITIES else ("public" if is_public else "private")
    draft = RecipeDraftV2.from_dict(
        {
            "title": title,
            "summary": summary,
            "servings": servings,
            "prep_time_min": prep_time,
            "cook_time_min": cook_time_min,
            "calories_per_serving": calories,
            "appliance": appliance or "Plită",
            "ingredients": ingredients,
            "instructions": instructions,
            "tags": tags or [],
            "dietary_flags": dietary_flags or [],
            "visibility": vis,
        }
    )
    ok, res = create_recipe_v2(user_id, draft, db_path=db_path)
    if not ok:
        raise ValueError("; ".join(res))  # type: ignore[arg-type]
    return int(res)  # type: ignore[arg-type]


def import_recipes_from_json(json_path: str, user_id: int | None = None, default_is_public: int = 1, db_path: str | None = None) -> tuple[int, str]:
    if not os.path.exists(json_path):
        return 0, f"Fișierul nu a fost găsit: {json_path}"
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            recipes_list = json.load(f)
    except Exception as e:
        return 0, f"Eroare la citirea JSON: {e}"
    if not isinstance(recipes_list, list):
        return 0, "Format invalid: fișierul JSON trebuie să conțină o listă de rețete."

    conn = get_db_connection(db_path)
    inserted_count = 0
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT LOWER(title) FROM recipes WHERE visibility = 'public' OR created_by_user_id = ?", (user_id,))
        existing_titles = {row[0] for row in cursor.fetchall()}
    finally:
        conn.close()

    for item in recipes_list:
        title = str(item.get("title", "")).strip()
        if not title or title.lower() in existing_titles:
            continue
        is_pub_val = int(item.get("is_public", default_is_public))
        payload = dict(item)
        payload.setdefault("visibility", "public" if is_pub_val else "private")
        ok, _ = create_recipe_v2(user_id, RecipeDraftV2.from_dict(payload), db_path=db_path)
        if ok:
            inserted_count += 1
            existing_titles.add(title.lower())
    return inserted_count, "Succes"


def is_favorite(user_id: int, recipe_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM favorites WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
        return cursor.fetchone() is not None
    finally:
        conn.close()


def toggle_favorite(user_id: int, recipe_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM favorites WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
        if cursor.fetchone():
            cursor.execute("DELETE FROM favorites WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
            conn.commit()
            return False
        cursor.execute("INSERT INTO favorites (user_id, recipe_id) VALUES (?, ?)", (user_id, recipe_id))
        conn.commit()
        return True
    finally:
        conn.close()


def toggle_like(user_id: int, recipe_id: int, db_path: str | None = None) -> tuple[bool, int]:
    recipe = get_recipe_by_id(recipe_id, viewer_user_id=user_id, db_path=db_path)
    if not recipe or recipe["visibility"] != "public":
        raise PermissionError("Poți aprecia doar rețetele publice.")
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM recipe_likes WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
        if cursor.fetchone():
            cursor.execute("DELETE FROM recipe_likes WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
            liked = False
        else:
            cursor.execute("INSERT INTO recipe_likes (user_id, recipe_id) VALUES (?, ?)", (user_id, recipe_id))
            liked = True
        conn.commit()
        cursor.execute("SELECT COUNT(*) FROM recipe_likes WHERE recipe_id = ?", (recipe_id,))
        return liked, int(cursor.fetchone()[0])
    finally:
        conn.close()


def add_or_update_review(user_id: int, recipe_id: int, rating: int, comment: str = "", db_path: str | None = None) -> tuple[bool, str]:
    try:
        rating_int = int(rating)
        if rating_int < 1 or rating_int > 5:
            return False, "Alege între 1 și 5 stele."
    except (ValueError, TypeError):
        return False, "Număr de stele invalid."

    recipe = get_recipe_by_id(recipe_id, viewer_user_id=user_id, db_path=db_path)
    if not recipe or (recipe["visibility"] != "public" and recipe["created_by_user_id"] != user_id):
        return False, "Nu ai permisiunea să evaluezi această rețetă."

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO reviews (user_id, recipe_id, rating, comment, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(user_id, recipe_id) DO UPDATE SET rating = excluded.rating, comment = excluded.comment, created_at = CURRENT_TIMESTAMP",
            (user_id, recipe_id, rating_int, (comment or "").strip()),
        )
        conn.commit()
        return True, "Review salvat cu succes!"
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def get_recipe_reviews(recipe_id: int, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT rev.id, COALESCE(u.display_name, u.username, 'Chef'), u.username, rev.rating, rev.comment, rev.created_at, rev.user_id "
            "FROM reviews rev JOIN users u ON rev.user_id = u.id WHERE rev.recipe_id = ? ORDER BY rev.created_at DESC",
            (recipe_id,),
        )
        return [
            {
                "id": r[0],
                "author": r[1],
                "author_username": r[2],
                "rating": r[3],
                "stars": "★" * r[3] + "☆" * (5 - r[3]),
                "comment": r[4],
                "created_at": r[5],
                "user_id": r[6],
            }
            for r in cursor.fetchall()
        ]
    finally:
        conn.close()


def get_recipe_rating_stats(recipe_id: int, db_path: str | None = None) -> dict[str, Any]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT ROUND(AVG(rating), 1), COUNT(*) FROM reviews WHERE recipe_id = ?", (recipe_id,))
        avg_rating, total_reviews = cursor.fetchone()
        avg_val = avg_rating if avg_rating is not None else 0.0
        return {"average": avg_val, "stars": format_stars(avg_val), "count": total_reviews}
    finally:
        conn.close()


def add_comment(user_id: int, recipe_id: int, body: str, parent_comment_id: int | None = None, db_path: str | None = None) -> tuple[bool, int | str]:
    recipe = get_recipe_by_id(recipe_id, viewer_user_id=user_id, db_path=db_path)
    if not recipe or recipe["visibility"] != "public":
        return False, "Comentariile sunt permise doar la rețetele publice."
    ok, clean_or_err = validate_comment_body(body)
    if not ok:
        return False, clean_or_err
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO recipe_comments (recipe_id, user_id, parent_comment_id, body) VALUES (?, ?, ?, ?)",
            (recipe_id, user_id, parent_comment_id, clean_or_err),
        )
        conn.commit()
        return True, int(cursor.lastrowid)
    finally:
        conn.close()


def get_recipe_comments(recipe_id: int, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT c.id, c.recipe_id, c.user_id, c.parent_comment_id, c.body, c.created_at, "
            "COALESCE(u.display_name, u.username, 'Chef'), u.username, u.avatar_color "
            "FROM recipe_comments c JOIN users u ON c.user_id = u.id WHERE c.recipe_id = ? ORDER BY c.created_at ASC, c.id ASC",
            (recipe_id,),
        )
        return [
            {
                "id": r[0],
                "recipe_id": r[1],
                "user_id": r[2],
                "parent_comment_id": r[3],
                "body": r[4],
                "created_at": r[5],
                "author_display_name": r[6],
                "author_username": r[7],
                "author_avatar_color": r[8] or "#3B8ED0",
            }
            for r in cursor.fetchall()
        ]
    finally:
        conn.close()


def delete_comment(user_id: int, comment_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM recipe_comments WHERE id = ? AND user_id = ?", (comment_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def fork_recipe_to_draft(user_id: int, source_recipe_id: int, visibility: str = "draft", db_path: str | None = None) -> tuple[bool, int | str]:
    source = get_recipe_by_id(source_recipe_id, viewer_user_id=user_id, db_path=db_path)
    if not source:
        return False, "Rețeta sursă nu există sau este privată."
    draft = RecipeDraftV2.from_legacy_recipe(source)
    if not draft.title.endswith("(Remix)"):
        draft.title = f"{draft.title[:110]} (Remix)"
    draft.visibility = visibility if visibility in ("draft", "private") else "draft"
    draft.forked_from_recipe_id = source_recipe_id
    draft.source_credit = None
    draft.author_type = "user"
    ok, res = create_recipe_v2(user_id, draft, db_path=db_path)
    if not ok:
        return False, "; ".join(res)  # type: ignore[arg-type]
    return True, int(res)  # type: ignore[arg-type]


def publish_recipe(user_id: int, recipe_id: int, db_path: str | None = None) -> tuple[bool, str]:
    return set_recipe_visibility(user_id, recipe_id, "public", db_path=db_path)


def unpublish_recipe(user_id: int, recipe_id: int, target_visibility: str = "private", db_path: str | None = None) -> tuple[bool, str]:
    return set_recipe_visibility(user_id, recipe_id, target_visibility if target_visibility in ("draft", "private") else "private", db_path=db_path)


def get_community_facets(user_id: int | None = None, db_path: str | None = None) -> dict[str, list[str]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        uid = user_id if user_id is not None else -1
        cursor.execute(
            "SELECT DISTINCT rt.tag FROM recipe_tags rt JOIN recipes r ON rt.recipe_id = r.id "
            "WHERE r.visibility = 'public' OR r.created_by_user_id = ? ORDER BY rt.tag ASC",
            (uid,),
        )
        tags = [row[0] for row in cursor.fetchall() if row[0]]
        cursor.execute(
            "SELECT DISTINCT r.appliance FROM recipes r "
            "WHERE (r.visibility = 'public' OR r.created_by_user_id = ?) AND r.appliance IS NOT NULL ORDER BY r.appliance ASC",
            (uid,),
        )
        appliances = [row[0] for row in cursor.fetchall() if row[0]]
        return {"tags": tags, "appliances": appliances}
    finally:
        conn.close()


# ==============================================================================
# 5. CHAT-TO-RECIPE SESSIONS & MESSAGES
# ==============================================================================


def create_chat_session(
    user_id: int,
    title: str = "Rețetă nouă cu Chef AI",
    source_recipe_id: int | None = None,
    initial_draft: RecipeDraftV2 | None = None,
    state: str | None = None,
    db_path: str | None = None,
) -> str:
    session_id = uuid.uuid4().hex
    draft_json = json.dumps(initial_draft.to_dict(), ensure_ascii=False) if initial_draft else "{}"
    init_state = state or (ChatState.REFINING if initial_draft else ChatState.EMPTY)
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO chat_sessions (id, user_id, title, state, source_recipe_id, draft_json, last_diff_json, open_questions_json, warnings_json) "
            "VALUES (?, ?, ?, ?, ?, ?, '{}', '[]', '[]')",
            (session_id, user_id, title[:120], init_state, source_recipe_id, draft_json),
        )
        conn.commit()
        return session_id
    finally:
        conn.close()


def _hydrate_session(row: tuple[Any, ...]) -> dict[str, Any]:
    sid, user_id, title, state, src_id, tgt_id, draft_json, diff_json, open_q_json, warn_json, created_at, updated_at = row
    draft = None
    if draft_json and draft_json != "{}":
        try:
            raw = json.loads(draft_json)
            if isinstance(raw, dict) and raw.get("title"):
                draft = RecipeDraftV2.from_dict(raw)
        except Exception:
            pass
    diff = None
    if diff_json and diff_json != "{}":
        try:
            diff = DraftDiff.from_dict(json.loads(diff_json))
        except Exception:
            pass
    try:
        open_q = json.loads(open_q_json) if open_q_json else []
    except Exception:
        open_q = []
    try:
        warnings = json.loads(warn_json) if warn_json else []
    except Exception:
        warnings = []
    return {
        "id": sid,
        "user_id": user_id,
        "title": title,
        "state": state,
        "source_recipe_id": src_id,
        "target_recipe_id": tgt_id,
        "draft": draft,
        "diff": diff,
        "open_questions": open_q,
        "warnings": warnings,
        "created_at": created_at,
        "updated_at": updated_at,
    }


def get_chat_session(session_id: str, user_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, title, state, source_recipe_id, target_recipe_id, draft_json, last_diff_json, "
            "open_questions_json, warnings_json, created_at, updated_at FROM chat_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        )
        row = cursor.fetchone()
        return _hydrate_session(row) if row else None
    finally:
        conn.close()


def list_chat_sessions(user_id: int, limit: int = 30, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, title, state, source_recipe_id, target_recipe_id, draft_json, last_diff_json, "
            "open_questions_json, warnings_json, created_at, updated_at FROM chat_sessions "
            "WHERE user_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (user_id, limit),
        )
        return [_hydrate_session(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def get_or_create_active_session(user_id: int, db_path: str | None = None) -> dict[str, Any]:
    sessions = list_chat_sessions(user_id, limit=1, db_path=db_path)
    if sessions:
        return sessions[0]
    sid = create_chat_session(user_id, db_path=db_path)
    return get_chat_session(sid, user_id, db_path=db_path)  # type: ignore[return-value]


def update_chat_session_state(
    session_id: str,
    user_id: int,
    state: str,
    draft: RecipeDraftV2 | None = None,
    diff: DraftDiff | None = None,
    open_questions: list[str] | None = None,
    warnings: list[str] | None = None,
    title: str | None = None,
    target_recipe_id: int | None = None,
    update_draft: bool = True,
    db_path: str | None = None,
) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        fields = ["state = ?", "updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = [state]
        if update_draft:
            fields.append("draft_json = ?")
            params.append(json.dumps(draft.to_dict(), ensure_ascii=False) if draft else "{}")
        if diff is not None:
            fields.append("last_diff_json = ?")
            params.append(json.dumps(diff.to_dict(), ensure_ascii=False))
        if open_questions is not None:
            fields.append("open_questions_json = ?")
            params.append(json.dumps(open_questions, ensure_ascii=False))
        if warnings is not None:
            fields.append("warnings_json = ?")
            params.append(json.dumps(warnings, ensure_ascii=False))
        if title is not None:
            fields.append("title = ?")
            params.append(title[:120])
        if target_recipe_id is not None:
            fields.append("target_recipe_id = ?")
            params.append(target_recipe_id)
        params.extend([session_id, user_id])
        cursor.execute(f"UPDATE chat_sessions SET {', '.join(fields)} WHERE id = ? AND user_id = ?", params)
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_chat_session(session_id: str, user_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def append_chat_message(
    session_id: str,
    user_id: int,
    role: str,
    text: str,
    image_path: str | None = None,
    draft_snapshot: RecipeDraftV2 | None = None,
    db_path: str | None = None,
) -> int:
    snap_json = json.dumps(draft_snapshot.to_dict(), ensure_ascii=False) if draft_snapshot else None
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO chat_messages (session_id, user_id, role, text, image_path, draft_snapshot_json) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, user_id, role, text, image_path, snap_json),
        )
        cursor.execute("UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?", (session_id, user_id))
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def get_session_messages(session_id: str, user_id: int, limit: int = 50, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, role, text, image_path, draft_snapshot_json, created_at FROM chat_messages "
            "WHERE session_id = ? AND user_id = ? ORDER BY id ASC LIMIT ?",
            (session_id, user_id, limit),
        )
        return [
            {"id": r[0], "role": r[1], "text": r[2], "image_path": r[3], "draft_snapshot_json": r[4], "created_at": r[5]}
            for r in cursor.fetchall()
        ]
    finally:
        conn.close()


def get_previous_draft_snapshot(session_id: str, user_id: int, current_draft: RecipeDraftV2 | None, db_path: str | None = None) -> RecipeDraftV2 | None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT draft_snapshot_json FROM chat_messages "
            "WHERE session_id = ? AND user_id = ? AND role = 'assistant' AND draft_snapshot_json IS NOT NULL ORDER BY id DESC LIMIT 10",
            (session_id, user_id),
        )
        current_dict = current_draft.to_dict() if current_draft else None
        for (snap_json,) in cursor.fetchall():
            try:
                parsed = json.loads(snap_json)
                if parsed and parsed != current_dict:
                    return RecipeDraftV2.from_dict(parsed)
            except Exception:
                continue
        return None
    finally:
        conn.close()


def save_ai_chat_message(user_id, role, text, image_path=None):
    session = get_or_create_active_session(user_id)
    append_chat_message(session["id"], user_id, role, text, image_path=image_path)


def get_ai_chat_history(user_id, limit=50):
    session = get_or_create_active_session(user_id)
    return get_session_messages(session["id"], user_id, limit=limit)


def clear_ai_chat_history(user_id):
    session = get_or_create_active_session(user_id)
    delete_chat_session(session["id"], user_id)


# ==============================================================================
# 6. VIRTUAL PANTRY, WEEKLY MEAL PLAN & SHOPPING LIST
# ==============================================================================


def upsert_pantry_item(
    user_id: int,
    name: str,
    quantity: float | None = None,
    unit: str = "",
    category: str | None = None,
    expires_on: str | None = None,
    merge_quantity: bool = True,
    db_path: str | None = None,
) -> int:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Numele ingredientului din cămară este obligatoriu.")
    norm_name = normalize_ingredient_key(clean_name)
    norm_unit = normalize_unit(unit)
    cat = (category or "").strip() or "Altele"
    exp = (expires_on or "").strip() or None

    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, quantity FROM pantry_items WHERE user_id = ? AND normalized_name = ? AND unit = ?", (user_id, norm_name, norm_unit))
        row = cursor.fetchone()
        if row:
            existing_id, existing_qty = row
            new_qty = quantity
            if merge_quantity and existing_qty is not None and quantity is not None:
                new_qty = round(float(existing_qty) + float(quantity), 2)
            cursor.execute(
                "UPDATE pantry_items SET name = ?, quantity = ?, category = ?, expires_on = COALESCE(?, expires_on), "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (clean_name, new_qty, cat, exp, existing_id),
            )
            conn.commit()
            return int(existing_id)

        cursor.execute(
            "INSERT INTO pantry_items (user_id, name, normalized_name, quantity, unit, category, expires_on) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, clean_name, norm_name, quantity, norm_unit, cat, exp),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def list_pantry_items(user_id: int, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, name, normalized_name, quantity, unit, category, expires_on, updated_at FROM pantry_items "
            "WHERE user_id = ? ORDER BY CASE WHEN expires_on IS NULL OR expires_on = '' THEN 1 ELSE 0 END, expires_on ASC, name ASC",
            (user_id,),
        )
        return [
            {"id": r[0], "user_id": r[1], "name": r[2], "normalized_name": r[3], "quantity": r[4], "unit": r[5] or "", "category": r[6] or "Altele", "expires_on": r[7], "updated_at": r[8]}
            for r in cursor.fetchall()
        ]
    finally:
        conn.close()


def delete_pantry_item(user_id: int, item_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pantry_items WHERE id = ? AND user_id = ?", (item_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def get_expiring_pantry_items(user_id: int, within_days: int = 3, today_date: date | None = None, db_path: str | None = None) -> list[dict[str, Any]]:
    ref = today_date or date.today()
    cutoff = (ref + timedelta(days=within_days)).isoformat()
    expiring: list[dict[str, Any]] = []
    for it in list_pantry_items(user_id, db_path=db_path):
        exp = it.get("expires_on")
        if exp and exp <= cutoff:
            try:
                days_left = (date.fromisoformat(exp) - ref).days
            except ValueError:
                days_left = 0
            enriched = dict(it)
            enriched["days_left"] = days_left
            expiring.append(enriched)
    return expiring


def add_meal_plan_entry(user_id: int, week_start: str, day_of_week: int, meal_slot: str, recipe_id: int, servings_planned: int = 1, notes: str = "", db_path: str | None = None) -> int:
    if day_of_week < 0 or day_of_week > 6:
        raise ValueError("day_of_week trebuie să fie între 0 (Luni) și 6 (Duminică).")
    if meal_slot not in VALID_MEAL_SLOTS:
        raise ValueError("Slot de masă invalid.")
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO meal_plan_entries (user_id, week_start, day_of_week, meal_slot, recipe_id, servings_planned, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, week_start, int(day_of_week), meal_slot, int(recipe_id), max(1, int(servings_planned)), notes.strip()),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def get_week_meal_plan(user_id: int, week_start: str, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT m.id, m.user_id, m.week_start, m.day_of_week, m.meal_slot, m.recipe_id, m.servings_planned, m.notes, "
            "r.title, r.calories, r.servings, r.appliance, COALESCE(r.prep_time, 0) + COALESCE(r.cook_time_min, 0), r.ingredients, r.recipe_json "
            "FROM meal_plan_entries m JOIN recipes r ON m.recipe_id = r.id WHERE m.user_id = ? AND m.week_start = ? ORDER BY m.day_of_week ASC, m.id ASC",
            (user_id, week_start),
        )
        return [
            {
                "id": r[0], "user_id": r[1], "week_start": r[2], "day_of_week": r[3], "meal_slot": r[4],
                "recipe_id": r[5], "servings_planned": r[6], "notes": r[7] or "", "recipe_title": r[8],
                "recipe_calories": int(r[9] or 0), "recipe_servings": int(r[10] or 2),
                "recipe_appliance": r[11] or "Plită", "total_time_min": int(r[12] or 0),
                "ingredients": r[13] or "", "recipe_json": r[14],
            }
            for r in cursor.fetchall()
        ]
    finally:
        conn.close()


def remove_meal_plan_entry(user_id: int, entry_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM meal_plan_entries WHERE id = ? AND user_id = ?", (entry_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def clear_week_meal_plan(user_id: int, week_start: str, db_path: str | None = None) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM meal_plan_entries WHERE user_id = ? AND week_start = ?", (user_id, week_start))
        conn.commit()
    finally:
        conn.close()


def replace_generated_shopping_items(user_id: int, week_start: str, items: list[dict[str, Any]], db_path: str | None = None) -> None:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM shopping_list_items WHERE user_id = ? AND week_start = ? AND is_manual = 0", (user_id, week_start))
        for it in items:
            cursor.execute(
                "INSERT INTO shopping_list_items (user_id, week_start, name, normalized_name, quantity, unit, category, is_checked, is_manual, source_recipes_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?)",
                (user_id, week_start, it["name"], it["normalized_name"], it.get("quantity"), it.get("unit", ""), it.get("category") or "Altele", json.dumps(it.get("source_recipes", []), ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def add_manual_shopping_item(user_id: int, week_start: str, name: str, quantity: float | None = None, unit: str = "", category: str | None = None, db_path: str | None = None) -> int:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Numele produsului este obligatoriu.")
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO shopping_list_items (user_id, week_start, name, normalized_name, quantity, unit, category, is_checked, is_manual, source_recipes_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, '[]')",
            (user_id, week_start, clean_name, normalize_ingredient_key(clean_name), quantity, normalize_unit(unit), (category or "").strip() or "Altele"),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def list_shopping_items(user_id: int, week_start: str, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, week_start, name, normalized_name, quantity, unit, category, is_checked, is_manual, source_recipes_json "
            "FROM shopping_list_items WHERE user_id = ? AND week_start = ? ORDER BY is_checked ASC, category ASC, name ASC",
            (user_id, week_start),
        )
        items = []
        for r in cursor.fetchall():
            try:
                sources = json.loads(r[10]) if r[10] else []
            except Exception:
                sources = []
            items.append(
                {"id": r[0], "user_id": r[1], "week_start": r[2], "name": r[3], "normalized_name": r[4], "quantity": r[5], "unit": r[6] or "", "category": r[7] or "Altele", "is_checked": bool(r[8]), "is_manual": bool(r[9]), "source_recipes": sources}
            )
        return items
    finally:
        conn.close()


def toggle_shopping_item(user_id: int, item_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT is_checked FROM shopping_list_items WHERE id = ? AND user_id = ?", (item_id, user_id))
        row = cursor.fetchone()
        if not row:
            return False
        new_val = 0 if row[0] else 1
        cursor.execute("UPDATE shopping_list_items SET is_checked = ? WHERE id = ? AND user_id = ?", (new_val, item_id, user_id))
        conn.commit()
        return bool(new_val)
    finally:
        conn.close()


def delete_shopping_item(user_id: int, item_id: int, db_path: str | None = None) -> bool:
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM shopping_list_items WHERE id = ? AND user_id = ?", (item_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def move_checked_to_pantry(user_id: int, week_start: str, db_path: str | None = None) -> int:
    checked = [it for it in list_shopping_items(user_id, week_start, db_path=db_path) if it["is_checked"]]
    for it in checked:
        upsert_pantry_item(user_id=user_id, name=it["name"], quantity=it["quantity"], unit=it["unit"], category=it["category"], merge_quantity=True, db_path=db_path)
        delete_shopping_item(user_id, it["id"], db_path=db_path)
    return len(checked)


init_db()
