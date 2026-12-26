"""Per-reply usage across sequential Tutor calls, including tools and retries."""
from __future__ import annotations

import json
import math


# USD per million input, output and cached input tokens. Fallback only.
# OpenRouter model pages checked 2026-12-26. The provider's
# reported cost takes priority, including discounted routes and zero cost.
RATES = {
    "openai/gpt-6-luna": (0.10, 0.50, 0.01),
    "deepseek/deepseek-v4.1-flash-1214": (0.02, 0.10, 0.018),
    "tencent/hy4.1-flash": (0.035, 0.1405, 0.0015),
    "openrouter/free": (0.0, 0.0, 0.0),
}


def _field(value, key):
    return value.get(key) if isinstance(value, dict) else getattr(value, key, None)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def reported_usage(response):
    return _field(response, "usage")


def estimate_input(request):
    prompt = {key: request[key] for key in ("messages", "tools", "tool_choice") if key in request}
    return (len(json.dumps(prompt, ensure_ascii=False, separators=(",", ":"), default=str)) + 3) // 4


def output_chars(message):
    size = sum(len(_field(message, key) or "") for key in ("content", "reasoning"))
    for call in _field(message, "tool_calls") or []:
        fn = _field(call, "function")
        size += len(_field(fn, "arguments") or "") + len(_field(fn, "name") or "")
    return size


class TutorUsage:
    """Emit cumulative snapshots, replacing the in-flight estimate on completion."""

    def __init__(self, model, emit):
        self.rates = RATES.get(model)
        self.emit = emit
        self.total = dict(input_tokens=0, output_tokens=0, cost_usd=0, estimated=False, unpriced=False)

    def report(self, prompt_estimate, output_length, usage=None, *, final=False):
        incoming = _field(usage, "prompt_tokens")
        outgoing = _field(usage, "completion_tokens")
        estimated = not (_number(incoming) and _number(outgoing))
        incoming = int(incoming) if _number(incoming) else prompt_estimate
        outgoing = int(outgoing) if _number(outgoing) else (output_length + 3) // 4
        cost = _field(usage, "cost")
        if not _number(cost) and self.rates:
            cached = _field(_field(usage, "prompt_tokens_details"), "cached_tokens")
            cached = min(incoming, int(cached)) if _number(cached) else 0
            base, output, discount = self.rates
            cost = ((incoming - cached) * base + cached * discount + outgoing * output) / 1e6
        prior = self.total
        snapshot = {
            "input_tokens": prior["input_tokens"] + incoming,
            "output_tokens": prior["output_tokens"] + outgoing,
            "cost_usd": prior["cost_usd"] + (cost if _number(cost) else 0),
            "estimated": prior["estimated"] or estimated,
            "unpriced": prior["unpriced"] or not _number(cost),
        }
        if final:
            self.total = snapshot
        if self.emit:
            self.emit({"event": "usage", "usage": snapshot})
