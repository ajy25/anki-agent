"""OpenRouter settings for Desktop."""
PROVIDERS = {
    "openrouter": {"label": "OpenRouter", "key_env": "OPENROUTER_API_KEY", "prefix": "sk-or-",
                   "keys_url": "https://openrouter.ai/settings/keys"},
}


def desktop_provider(value: str | None = None) -> str:
    provider = value or "openrouter"
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("Use an OpenRouter API key.")
    return provider
