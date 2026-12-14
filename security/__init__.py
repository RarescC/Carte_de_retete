"""Security boundary: API keys, .env loading, password hashing, permissions, and AI/URL guardrails."""

from security.secrets_manager import (
    clear_local_env_cache,
    get_configured_api_key,
    get_device_id,
    get_device_name,
    hash_password,
    load_security_env,
    save_api_credentials,
    validate_user_email,
    verify_password,
)
from security.access_and_guards import (
    ALLERGY_KEYWORDS,
    NON_CULINARY_PATTERNS,
    can_modify_recipe,
    can_view_recipe,
    check_local_guardrails,
    extract_supported_recipe_url,
    is_safe_public_recipe_url,
    sanitize_no_video_links,
    strip_urls_and_promo_lines,
    validate_comment_body,
    validate_profile_update,
)

__all__ = [
    "ALLERGY_KEYWORDS",
    "NON_CULINARY_PATTERNS",
    "can_modify_recipe",
    "can_view_recipe",
    "check_local_guardrails",
    "clear_local_env_cache",
    "extract_supported_recipe_url",
    "get_configured_api_key",
    "get_device_id",
    "get_device_name",
    "hash_password",
    "is_safe_public_recipe_url",
    "load_security_env",
    "sanitize_no_video_links",
    "save_api_credentials",
    "strip_urls_and_promo_lines",
    "validate_comment_body",
    "validate_profile_update",
    "validate_user_email",
    "verify_password",
]
