"""
Secrets, API Key Resolution, Password Hashing & Device Session Identifiers.
All sensitive credential logic lives inside security/ (gitignored .env supported).
"""

from __future__ import annotations

import os
import platform
import uuid
from typing import Callable

import bcrypt
from email_validator import EmailNotValidError, validate_email


SECURITY_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SECURITY_DIR)
ENV_CANDIDATES = (
    os.path.join(SECURITY_DIR, ".env"),
    os.path.join(PROJECT_ROOT, ".env"),
)

_ENV_CACHE: dict[str, str] | None = None


def clear_local_env_cache() -> None:
    global _ENV_CACHE
    _ENV_CACHE = None


def load_security_env(force_reload: bool = False) -> dict[str, str]:
    """Read key=value pairs from gitignored security/.env or .env without logging secrets."""
    global _ENV_CACHE
    if _ENV_CACHE is not None and not force_reload:
        return dict(_ENV_CACHE)

    loaded: dict[str, str] = {}
    for env_path in ENV_CANDIDATES:
        if not os.path.exists(env_path):
            continue
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    k = key.strip()
                    v = val.strip().strip('"').strip("'")
                    if k and k not in loaded:
                        loaded[k] = v
        except Exception:
            continue
    _ENV_CACHE = loaded
    return dict(loaded)


def get_configured_api_key(
    get_setting_fn: Callable[[str], str | None] | None = None,
) -> tuple[str, str]:
    """
    Resolve Gemini or OpenAI API key in priority order:
    1. Process environment (GEMINI_API_KEY / OPENAI_API_KEY)
    2. Gitignored security/.env or .env
    3. App settings table in SQLite (if get_setting_fn provided)
    """
    env_vars = load_security_env()

    for source_val in (
        os.environ.get("GEMINI_API_KEY", ""),
        env_vars.get("GEMINI_API_KEY", ""),
    ):
        if source_val and source_val.strip():
            return source_val.strip(), "gemini"

    if get_setting_fn is not None:
        key = get_setting_fn("gemini_api_key")
        if key and str(key).strip():
            return str(key).strip(), "gemini"

    for source_val in (
        os.environ.get("OPENAI_API_KEY", ""),
        env_vars.get("OPENAI_API_KEY", ""),
    ):
        if source_val and source_val.strip():
            return source_val.strip(), "openai"

    if get_setting_fn is not None:
        key = get_setting_fn("openai_api_key")
        if key and str(key).strip():
            return str(key).strip(), "openai"

    return "", "none"


def save_api_credentials(
    provider: str,
    api_key: str,
    set_setting_fn: Callable[[str, str], None],
) -> None:
    if provider == "gemini":
        set_setting_fn("gemini_api_key", (api_key or "").strip())
    elif provider == "openai":
        set_setting_fn("openai_api_key", (api_key or "").strip())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def validate_user_email(email: str, check_deliverability: bool = False) -> tuple[bool, str]:
    if not email or not isinstance(email, str):
        return False, "Adresa de email este obligatorie."
    try:
        info = validate_email(email.strip(), check_deliverability=check_deliverability)
        return True, info.normalized
    except EmailNotValidError as e:
        return False, str(e)
    except Exception as e:
        return False, str(e)


def get_device_id() -> str:
    """Identify the local device for optional 'remember me' sessions."""
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography")
        guid, _ = winreg.QueryValueEx(key, "MachineGuid")
        if guid and str(guid).strip():
            return f"WIN-GUID-{str(guid).strip()}"
    except Exception:
        pass

    mac = uuid.getnode()
    node = platform.node()
    return f"DEV-{uuid.uuid5(uuid.NAMESPACE_DNS, f'{node}-{mac}')}"


def get_device_name() -> str:
    return platform.node() or "Laptop"
