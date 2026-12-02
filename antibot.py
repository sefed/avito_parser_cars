"""Mandatory browser patches, installed before the first site navigation."""

from avito import ParseError


def configure_context(context):
    try:
        from playwright_stealth import ALL_EVASIONS_DISABLED_KWARGS, Stealth
    except ImportError as error:
        raise ParseError(
            "Для обязательного stealth установите зависимости: python -m pip install -r requirements.txt."
        ) from error

    # Preserve the actual browser's UA, platform, CPU and GPU. Package defaults
    # would otherwise introduce a fabricated fingerprint inconsistent with Edge.
    options = {
        **ALL_EVASIONS_DISABLED_KWARGS,
        "navigator_webdriver": True,
        "navigator_languages": True,
        "navigator_permissions": True,
        "navigator_plugins": True,
        "iframe_content_window": True,
        "navigator_languages_override": ("ru-RU", "ru"),
        "navigator_platform_override": None,
        "init_scripts_only": True,
    }
    Stealth(**options).apply_stealth_sync(context)
