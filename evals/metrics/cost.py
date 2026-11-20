"""Price provider usage from the published rate table. Gemma stays blank."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Published short-context rates (spec, 2026-11-20). Input then output, USD per 1M tokens.
_TOKEN_RATES: dict[str, tuple[float, float]] = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6-sol": (2.0, 10.0),
    "gpt-4o-mini-tts": (0.60, 12.0),
}
_WHISPER = "whisper-1"
_WHISPER_USD_PER_MIN = 0.006
_TTS = "gpt-4o-mini-tts"
# Spec: until a TTS response with usage is seen, budget this much per AI-voice case.
SPEECH_BUDGET_USD = 0.05


@dataclass(frozen=True)
class ProviderCall:
    """One provider call. ``usage`` is the JSON usage object, or None when the body had none."""

    model: str
    provider: str = ""
    usage: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Cost:
    """Known-model dollars. Gemma calls are counted and their dollars stay None."""

    usd: float
    calls_by_model: dict[str, int]
    usd_by_model: dict[str, float | None]
    has_gemma: bool


def price_calls(calls: list[ProviderCall] | tuple[ProviderCall, ...]) -> Cost:
    """Sum token or Whisper-duration fields. A call with no usage adds no dollars."""
    counts: dict[str, int] = {}
    dollars: dict[str, float] = {}
    has_gemma = False
    for call in calls:
        model = call.model or call.provider or "unknown"
        counts[model] = counts.get(model, 0) + 1
        family = _family(call)
        if family == "gemma":
            has_gemma = True
            continue
        dollars[model] = dollars.get(model, 0.0) + _dollars(family, call.usage)
    usd_by_model: dict[str, float | None] = {}
    for model in counts:
        if _named_gemma(model):
            usd_by_model[model] = None
        else:
            usd_by_model[model] = dollars.get(model, 0.0)
    priced = sum(amount for amount in usd_by_model.values() if amount is not None)
    return Cost(usd=priced, calls_by_model=counts, usd_by_model=usd_by_model, has_gemma=has_gemma)


def provider_calls(rows: list[dict[str, Any]]) -> list[ProviderCall]:
    """``ProviderCall`` per harness usage row (``{"model": str, "usage": dict}``)."""
    calls: list[ProviderCall] = []
    for row in rows:
        model = row.get("model")
        usage = row.get("usage")
        calls.append(
            ProviderCall(
                model=model if isinstance(model, str) else "",
                usage=usage if isinstance(usage, Mapping) else None,
            )
        )
    return calls


def speech_usd(cost: Cost, *, voiced: bool) -> float:
    """Measured TTS dollars when a TTS usage was priced, else the per-case budget for AI voice."""
    if not voiced:
        return 0.0
    measured = [usd for model, usd in cost.usd_by_model.items() if _is_tts(model) and usd]
    return sum(measured) if measured else SPEECH_BUDGET_USD


def _is_tts(model: str) -> bool:
    folded = model.casefold()
    return folded == _TTS or folded.startswith(_TTS + "-")


def _family(call: ProviderCall) -> str | None:
    if call.provider.casefold() == "gemma" or _named_gemma(call.model):
        return "gemma"
    folded = call.model.casefold()
    if folded == _WHISPER or folded.startswith(_WHISPER + "-"):
        return _WHISPER
    for key in _TOKEN_RATES:
        if folded == key or folded.startswith(key + "-"):
            return key
    return None


def _named_gemma(model: str) -> bool:
    return "gemma" in model.casefold()


def _dollars(family: str | None, usage: Mapping[str, Any] | None) -> float:
    if family is None or not usage:
        return 0.0
    if family == _WHISPER:
        minutes = _minutes(usage)
        return 0.0 if minutes is None else minutes * _WHISPER_USD_PER_MIN
    rates = _TOKEN_RATES[family]
    incoming, outgoing = _tokens(usage)
    return incoming / 1_000_000 * rates[0] + outgoing / 1_000_000 * rates[1]


def _minutes(usage: Mapping[str, Any]) -> float | None:
    if _number(usage.get("minutes")) is not None:
        return _number(usage.get("minutes"))
    for key in ("seconds", "duration"):
        seconds = _number(usage.get(key))
        if seconds is not None:
            return seconds / 60.0
    return None


def _tokens(usage: Mapping[str, Any]) -> tuple[float, float]:
    """Input and output counts. A split wins over ``total_tokens`` so the total is not added twice."""
    incoming = _number(usage.get("input_tokens"))
    if incoming is None:
        incoming = _number(usage.get("prompt_tokens"))
    if incoming is None:
        incoming = _detail(usage.get("input_token_details"), "text_tokens")
    outgoing = _number(usage.get("output_tokens"))
    if outgoing is None:
        outgoing = _number(usage.get("completion_tokens"))
    if outgoing is None:
        outgoing = _detail(usage.get("output_token_details"), "audio_tokens")
    if incoming is None and outgoing is None:
        total = _number(usage.get("total_tokens"))
        return (0.0, 0.0) if total is None else (total, 0.0)
    return (0.0 if incoming is None else incoming, 0.0 if outgoing is None else outgoing)


def _detail(value: Any, key: str) -> float | None:
    if not isinstance(value, Mapping):
        return None
    return _number(value.get(key))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
