"""
LLM service wrapper - one function, three providers.

    from app.services.llm import generate_text
    text = generate_text("Write a job description for a payroll executive",
                         system="You are an HR assistant for an Indian company.")

The provider is chosen with LLM_PROVIDER in .env:
    openai -> OpenAI Chat Completions   (OPENAI_API_KEY, OPENAI_MODEL)
    claude -> Anthropic Messages API    (ANTHROPIC_API_KEY, ANTHROPIC_MODEL, ANTHROPIC_EFFORT)
    ollama -> local Ollama /api/chat    (OLLAMA_BASE_URL, OLLAMA_MODEL)
    disabled (default) -> raises LLMDisabledError

All provider errors are normalised to `LLMError` with a user-safe message;
the original exception is logged server-side.

Privacy note (DPDP): do not send Aadhaar, PAN, bank or salary data to an
external provider. Use Ollama if prompts must contain personal data.
"""
from __future__ import annotations

import logging
from functools import lru_cache

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """User-safe LLM failure."""


class LLMDisabledError(LLMError):
    pass


def generate_text(
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int | None = None,
    provider: str | None = None,
) -> str:
    """Generate text from a prompt with the configured provider. Returns plain text."""
    provider = (provider or settings.llm_provider).lower()
    max_tokens = max_tokens or settings.llm_max_tokens
    if provider == "disabled":
        raise LLMDisabledError("AI features are disabled. Set LLM_PROVIDER in .env to enable them.")
    try:
        if provider == "openai":
            return _openai(prompt, system, max_tokens)
        if provider == "claude":
            return _claude(prompt, system, max_tokens)
        if provider == "ollama":
            return _ollama(prompt, system, max_tokens)
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalise every SDK/network error
        logger.exception("LLM call failed", extra={"provider": provider})
        raise LLMError("The AI service is unavailable right now. Please try again later.") from exc
    raise LLMError(f"Unknown LLM provider '{provider}'")


# ---------------------------------------------------------------------------
# Claude (Anthropic SDK)
# ---------------------------------------------------------------------------
@lru_cache
def _anthropic_client():
    import anthropic

    # With no explicit key the SDK resolves ANTHROPIC_API_KEY / auth profiles itself.
    kwargs = {"timeout": settings.llm_timeout_seconds, "max_retries": 2}
    if settings.anthropic_api_key:
        kwargs["api_key"] = settings.anthropic_api_key
    return anthropic.Anthropic(**kwargs)


def _claude(prompt: str, system: str | None, max_tokens: int) -> str:
    import anthropic

    params = {
        "model": settings.anthropic_model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        "output_config": {"effort": settings.anthropic_effort},
        # On a safety decline, let the API retry on a fallback model in the same call.
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }
    if system:
        params["system"] = system
    try:
        response = _anthropic_client().beta.messages.create(**params)
    except anthropic.RateLimitError as exc:
        raise LLMError("The AI service is busy. Please try again in a minute.") from exc
    except anthropic.APIStatusError as exc:
        logger.error("Claude API error", extra={"status": exc.status_code, "type": getattr(exc, "type", None)})
        raise LLMError("The AI service rejected the request.") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMError("Could not reach the AI service.") from exc

    if response.stop_reason == "refusal":
        raise LLMError("The AI declined this request. Try rephrasing it.")
    text = "".join(block.text for block in response.content if block.type == "text")
    if response.stop_reason == "max_tokens":
        logger.warning("Claude response truncated at max_tokens", extra={"max_tokens": max_tokens})
    return text.strip()


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------
@lru_cache
def _openai_client():
    from openai import OpenAI

    if not settings.openai_api_key:
        raise LLMError("OPENAI_API_KEY is not set")
    return OpenAI(api_key=settings.openai_api_key, timeout=settings.llm_timeout_seconds, max_retries=2)


def _openai(prompt: str, system: str | None, max_tokens: int) -> str:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    response = _openai_client().chat.completions.create(
        model=settings.openai_model, messages=messages, max_completion_tokens=max_tokens
    )
    return (response.choices[0].message.content or "").strip()


# ---------------------------------------------------------------------------
# Ollama (local)
# ---------------------------------------------------------------------------
def _ollama(prompt: str, system: str | None, max_tokens: int) -> str:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    resp = httpx.post(
        f"{settings.ollama_base_url.rstrip('/')}/api/chat",
        json={"model": settings.ollama_model, "messages": messages, "stream": False,
              "options": {"num_predict": max_tokens}, "keep_alive": settings.ollama_keep_alive},
        timeout=settings.llm_timeout_seconds,
    )
    resp.raise_for_status()
    return (resp.json().get("message", {}).get("content") or "").strip()
