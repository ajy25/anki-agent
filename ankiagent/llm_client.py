"""Chat and model selection use one OpenRouter account."""
from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# OpenRouter catalog checked 2026-12-26. Fallback prices live in tutor_usage.py.
LUNA = "openai/gpt-6-luna"
DEEPSEEK = "deepseek/deepseek-v4.1-flash-1214"
HY = "tencent/hy4.1-flash"
FREE_ROUTER = "openrouter/free"
OPENROUTER_MODELS = {
    LUNA: "GPT-6 Luna",
    DEEPSEEK: "DeepSeek V4.1 Flash 1214",
    HY: "Hy4.1 Flash",
    FREE_ROUTER: "OpenRouter Free Router",
}
EFFORTS = {
    LUNA: ("none", "low", "medium", "high", "xhigh", "max"),
    DEEPSEEK: ("none", "low", "high", "max"),
    HY: ("none", "high"),
    FREE_ROUTER: ("auto",),
}


def effort_levels(model: str) -> tuple[str, ...]:
    return EFFORTS.get(model, ("low", "medium", "high"))


def get_effort(model: str, selected: str | None = None) -> str:
    levels = effort_levels(model)
    if selected is not None:
        if selected not in levels:
            raise ValueError("Unsupported reasoning effort for this model.")
        return selected
    default = os.getenv("LLM_REASONING_EFFORT", "").strip()
    return default if default in levels else ("low" if "low" in levels else levels[0])


_OPENROUTER_CLIENT = None


def get_model(selected: str | None = None) -> str:
    if selected is not None:
        if not isinstance(selected, str) or selected not in available_models():
            raise ValueError("Unsupported model. Choose a model from the model picker.")
        return selected
    # Ignore stale model IDs from an old provider configuration.
    if "ANKIAGENT_PROVIDERS" not in os.environ and os.getenv("LLM_PROVIDER", "openrouter").lower() == "openrouter":
        configured = os.getenv("LLM_MODEL", "").strip()
        if configured and not configured.lower().startswith("google/gemini"):
            return configured
    return LUNA


def available_models() -> dict[str, str]:
    models = OPENROUTER_MODELS.copy()
    default = get_model()
    models.setdefault(default, default)
    return models


def model_groups() -> dict[str, dict[str, str]]:
    return {"OpenRouter": available_models()}


def get_client(model: str | None = None):
    global _OPENROUTER_CLIENT
    if _OPENROUTER_CLIENT is None:
        from openai import OpenAI
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("Set your OpenRouter API key in Setup.")
        _OPENROUTER_CLIENT = OpenAI(api_key=key, base_url=OPENROUTER_BASE_URL, max_retries=0)
    return _OPENROUTER_CLIENT


def reasoning_kwargs(model: str | None = None, effort: str | None = None) -> dict:
    level = get_effort(model or get_model(), effort)
    # Free Router can choose a different model on each call. Auto is a UI
    # setting only, so let the chosen model use its own reasoning defaults.
    if level == "auto":
        return {}
    return {"extra_body": {"reasoning": {"effort": level}}}


def reset_clients() -> None:
    global _OPENROUTER_CLIENT
    _OPENROUTER_CLIENT = None


def request_kwargs(kwargs: dict) -> dict:
    """Translate shared request options into OpenRouter's supported schema."""
    out = dict(kwargs)
    if "max_completion_tokens" in out:
        out["max_tokens"] = out.pop("max_completion_tokens")
    # Reasoning and the visible response share the provider's completion budget.
    level = out.get("extra_body", {}).get("reasoning", {}).get("effort")
    budget = {"medium": 3072, "high": 6144, "xhigh": 8192, "max": 12288}.get(level)
    if budget and "max_tokens" in out:
        out["max_tokens"] = max(budget, out["max_tokens"])
        if "timeout" in out:
            out["timeout"] = max(90, out["timeout"])
    if out.get("model") in (LUNA, DEEPSEEK, FREE_ROUTER):
        out.pop("temperature", None)
    return out
