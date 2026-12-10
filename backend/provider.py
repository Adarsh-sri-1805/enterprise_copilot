"""Shared Gemini and Groq transport for connection checks and CrewAI calls."""
import os
import time

import httpx

from backend.config import ROOT, api_key
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_STORAGE_DIR", str(ROOT / "runtime" / "crewai"))

ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}


def generate(provider, model, messages, override=None):
    key = override or api_key(provider)
    if provider not in ENDPOINTS or not model or not key:
        raise ValueError("Choose Gemini or Groq and supply a model ID and backend API key.")
    if provider == "gemini":
        model = model.removeprefix("models/")
    detail = "Provider unavailable. Retry later."
    with httpx.Client(timeout=12) as client:
        for attempt in range(2):
            try:
                response = client.post(
                    ENDPOINTS[provider],
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "messages": messages},
                )
            except httpx.RequestError:
                detail = "Provider timed out or could not be reached."
            else:
                if response.status_code == 429:
                    raise ValueError("Provider rate limit reached. Retry later.")
                if response.status_code < 500:
                    if response.is_error:
                        raise ValueError(f"Provider returned HTTP {response.status_code}. Check the model and credentials.")
                    try:
                        answer = response.json()["choices"][0]["message"]["content"]
                    except (ValueError, KeyError, IndexError, TypeError):
                        raise ValueError("Provider returned an unreadable completion.") from None
                    if not isinstance(answer, str) or not answer.strip():
                        raise ValueError("The provider returned an empty completion.")
                    return answer.strip()
                detail = f"Provider returned HTTP {response.status_code}. Retry later."
            if attempt == 0:
                time.sleep(0.4)
    raise ValueError(detail)


def test_connection(provider, model, override=None):
    generate(provider, model, [{"role": "user", "content": "Reply OK."}], override)


def crewai_llm(provider, model):
    """Construct the LLM transport without starting an agent workflow."""
    from crewai import BaseLLM

    class ProviderLLM(BaseLLM):
        def call(self, messages, tools=None, callbacks=None, available_functions=None, **kwargs):
            if isinstance(messages, str):
                messages = [{"role": "user", "content": messages}]
            return generate(provider, model, messages)

        def supports_stop_words(self):
            return False

    if provider not in ENDPOINTS or not model or not api_key(provider):
        raise ValueError("Configure the provider and model before initializing CrewAI.")
    return ProviderLLM(model=model)

