"""Provider transport shared by chat, connection tests and CrewAI."""
import logging
import os
import time

import httpx

from backend.config import ROOT, api_key

for name, value in {
    "CREWAI_DISABLE_TELEMETRY": "true", "CREWAI_TRACING_ENABLED": "false",
    "OTEL_SDK_DISABLED": "true", "CREWAI_STORAGE_DIR": str(ROOT / "runtime" / "crewai"),
}.items():
    os.environ.setdefault(name, value)

BASES = {
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}
CLIENT = httpx.Client(limits=httpx.Limits(max_connections=12, max_keepalive_connections=6))
logger = logging.getLogger("workbench.performance")


def metric(operation, started, **fields):
    if os.getenv("CREWAI_DEBUG", "").lower() in ("1", "true"):
        logger.warning("%s duration_ms=%d %s", operation, (time.monotonic()-started)*1000, fields)


class ProviderError(ValueError):
    def __init__(self, code, message, transient=False, retry_after=0):
        super().__init__(message)
        self.code, self.transient, self.retry_after = code, transient, retry_after


def endpoint(provider):
    try:
        base = httpx.URL(os.getenv(f"{provider.upper()}_BASE_URL", BASES[provider]).rstrip("/"))
    except httpx.InvalidURL:
        raise ProviderError("configuration", "Provider base URL is invalid.") from None
    if base.scheme != "https" or not base.host or base.username or base.password or base.query or base.fragment:
        raise ProviderError("configuration", "Provider base URL must be an HTTPS API root without embedded credentials.")
    return str(base).rstrip("/") + "/chat/completions"


def generate(provider, model, messages, override=None, *, deadline=None, cancelled=None):
    key = override or api_key(provider)
    if provider not in BASES or not model or not key:
        raise ProviderError("configuration", "Select a provider and configure its model ID and API key in Settings.")
    if provider == "gemini":
        model = model.removeprefix("models/")
    url = endpoint(provider)
    payload = {"model": model, "messages": messages}
    if provider == "openrouter":
        payload["reasoning"] = {"exclude": True}
        if "gpt-oss" in model:
            payload["reasoning"]["effort"] = "low"
    deadline = deadline or (time.monotonic() + 34)
    for attempt in range(2):
        if cancelled:
            cancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError("deadline", "The AI operation reached its deadline. Retry with a shorter request.", True)
        started = time.monotonic()
        try:
            response = CLIENT.post(url, headers={"Authorization": f"Bearer {key}"},
                                   json=payload,
                                   timeout=httpx.Timeout(min(remaining, 18), connect=min(remaining, 4)))
        except httpx.TimeoutException:
            error = ProviderError("timeout", f"{provider} did not respond within the request time limit.", True)
        except (httpx.ProxyError, httpx.ConnectError, httpx.NetworkError, httpx.RemoteProtocolError):
            error = ProviderError("network", f"Could not connect to {provider}. Check DNS, TLS, and network or proxy settings.", True)
        else:
            status = response.status_code
            if status in (401, 403):
                raise ProviderError("credentials", f"{provider} rejected access. Check the API key and model permissions.")
            if status in (400, 404, 422):
                try:
                    detail = str(response.json().get("error", {})).lower()
                except (ValueError, AttributeError):
                    detail = ""
                if "model" in detail or status == 404:
                    raise ProviderError("model", f"{provider} could not use that model. Check the model ID and its availability.")
                raise ProviderError("request", f"{provider} rejected the request. Check the model's chat compatibility.")
            if status == 402:
                raise ProviderError("billing", f"{provider} requires credits or billing access for this model.")
            if status == 429:
                header = response.headers.get("Retry-After", "")
                delay = float(header) if header.isdigit() else 0
                raise ProviderError("rate_limit", f"{provider} rate limit reached. Wait and retry.", True, delay)
            if status >= 500 or status == 408:
                error = ProviderError("upstream", f"{provider} returned HTTP {status}. Retry later.", True)
            elif not response.is_success:
                raise ProviderError("http", f"{provider} returned HTTP {status}.")
            else:
                try:
                    result = response.json()
                    answer = result["choices"][0]["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError):
                    raise ProviderError("malformed", f"{provider} returned a malformed chat response.", True) from None
                if not isinstance(answer, str) or not answer.strip():
                    finish = result["choices"][0].get("finish_reason")
                    if finish == "content_filter":
                        raise ProviderError("filtered", f"{provider} filtered the requested response.")
                    error = ProviderError("empty_answer", f"{provider} returned no final answer text.", True)
                else:
                    if cancelled:
                        cancelled()
                    metric("provider", started, provider=provider, model=model, tokens=(result.get("usage") or {}).get("total_tokens"))
                    return answer.strip()
        metric("provider", started, provider=provider, model=model, error=error.code)
        if attempt or deadline - time.monotonic() < 1:
            raise error
        time.sleep(0.5)


def test_connection(provider, model, override=None):
    generate(provider, model, [{"role": "user", "content": "Reply with OK."}], override)


def configured_targets(cfg, fast=False):
    primary = cfg["provider"]
    pairs = [(primary, (cfg.get("chat_model") if fast else None) or cfg["model"])]
    if primary != "offline" and cfg.get("fallback_provider") and cfg["fallback_provider"] != primary:
        pairs.append((cfg["fallback_provider"], cfg.get("fallback_model")))
    return [(provider, model) for provider, model in pairs if provider in BASES and model and api_key(provider)]


def complete(targets, messages, deadline=None, cancelled=None):
    if not targets:
        raise ProviderError("configuration", "Configure an AI provider, model, and key in Settings.")
    deadline = deadline or time.monotonic()+45
    for index, (name, model) in enumerate(targets):
        try:
            return generate(name, model, messages, deadline=deadline, cancelled=cancelled)
        except ProviderError as exc:
            if not exc.transient or index == len(targets)-1:
                raise


def crewai_llm(provider, model, *, targets=None, deadline=None, cancelled=None):
    from crewai import BaseLLM

    class ProviderLLM(BaseLLM):
        def call(self, messages, tools=None, callbacks=None, available_functions=None, **kwargs):
            if isinstance(messages, str):
                messages = [{"role": "user", "content": messages}]
            return complete(targets or [(provider, model)], messages, deadline, cancelled)

        def supports_stop_words(self):
            return False

    return ProviderLLM(model=model or "configured-provider")

