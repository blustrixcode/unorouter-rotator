"""Pure Python rotation engine for UnoRouter free models."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import threading
import time
from typing import Any

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError

BASE_URL = "https://api.unorouter.com/v1"
DEFAULT_COOLDOWN_SECONDS = 60.0
_PLACEHOLDER_KEYS = {"", "sk-...", "your-api-key", "your-unorouter-api-key"}

DEFAULT_FREE_MODELS: list[str] = [
    "gpt-oss-120b:free",
    "glm-5.3:free",
    "deepseek-v4-flash:free",
    "qwen3.5:free",
    "llama-3.3-70b:free",
    "mistral-small:free",
    "gemma-3-27b:free",
    "phi-4:free",
]


def _normalize_api_key(api_key: str | None) -> str:
    """Strip whitespace/quotes and treat template placeholder values as empty."""
    cleaned = (api_key or "").strip().strip("\"'")
    if cleaned.lower() in _PLACEHOLDER_KEYS:
        return ""
    return cleaned


def fetch_free_models(api_key: str, base_url: str = BASE_URL) -> list[str]:
    """Fetch live ':free' model IDs from UnoRouter's OpenAI-compatible /models endpoint."""
    cleaned_key = _normalize_api_key(api_key)
    if not cleaned_key:
        raise ValueError(
            "UnoRouter API key is required. Set UNOROUTER_API_KEY in .env or enter it in the UI."
        )
    client = OpenAI(
        api_key=cleaned_key,
        base_url=base_url,
        max_retries=0,
        timeout=15.0,
    )
    response = client.models.list()
    models: list[str] = []
    seen: set[str] = set()
    for item in getattr(response, "data", []) or []:
        model_id = (getattr(item, "id", None) or "").strip()
        if model_id.endswith(":free") and model_id not in seen:
            models.append(model_id)
            seen.add(model_id)
    if not models:
        raise RuntimeError(
            "No ':free' models were returned by UnoRouter /v1/models."
        )
    return sorted(models)


class FreeModelRotator:
    """Round-robin model rotator with Retry-After cooldown tracking."""

    def __init__(
        self,
        api_key: str,
        models: list[str] | None = None,
    ) -> None:
        raw_models = DEFAULT_FREE_MODELS if models is None else models
        cleaned_models: list[str] = []
        seen: set[str] = set()
        for model in raw_models:
            name = model.strip()
            if name and name not in seen:
                cleaned_models.append(name)
                seen.add(name)

        if not cleaned_models:
            raise ValueError("At least one model must be provided.")

        self.api_key = _normalize_api_key(api_key)
        self.models: list[str] = cleaned_models
        # Disable SDK-level retries so 429/5xx errors immediately trigger model rotation.
        self._client: OpenAI | None = (
            OpenAI(
                api_key=self.api_key,
                base_url=BASE_URL,
                max_retries=0,
                timeout=30.0,
            )
            if self.api_key
            else None
        )

        self._lock = threading.Lock()
        self._cooldowns: dict[str, float] = {model: 0.0 for model in self.models}
        self._next_index: int = 0
        self.requests_sent: int = 0
        self.rate_limit_hits: int = 0
        self.rotations: int = 0
        self._models_used: set[str] = set()
        self._event_log: list[dict[str, Any]] = []

    @property
    def event_log(self) -> list[dict[str, Any]]:
        """Return a thread-safe shallow copy of the in-memory event log."""
        with self._lock:
            return [dict(entry) for entry in self._event_log]

    def _log_event_locked(self, model: str, event: str, detail: str) -> None:
        self._event_log.append(
            {
                "timestamp": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "model": model,
                "event": event,
                "detail": detail,
            }
        )

    @staticmethod
    def _parse_retry_after(exc: RateLimitError) -> float:
        """Extract Retry-After seconds from RateLimitError headers, defaulting to 60s."""
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None)
        if not headers:
            return DEFAULT_COOLDOWN_SECONDS

        raw_value: str | None = headers.get("retry-after")
        if raw_value is None and isinstance(headers, dict):
            for key, val in headers.items():
                if str(key).lower() == "retry-after":
                    raw_value = str(val)
                    break

        if raw_value is None:
            return DEFAULT_COOLDOWN_SECONDS

        text = str(raw_value).strip()
        if not text:
            return DEFAULT_COOLDOWN_SECONDS

        try:
            seconds = float(text)
            if math.isfinite(seconds):
                return max(1.0, seconds) if seconds <= 0 else seconds
        except ValueError:
            pass

        try:
            retry_dt = parsedate_to_datetime(text)
            if retry_dt.tzinfo is None:
                retry_dt = retry_dt.replace(tzinfo=timezone.utc)
            delta = (retry_dt - datetime.now(timezone.utc)).total_seconds()
            return max(1.0, delta)
        except (TypeError, ValueError):
            return DEFAULT_COOLDOWN_SECONDS

    def _pick_next_model_locked(self, now: float) -> tuple[str | None, float]:
        """Return (model, 0.0) if one is ready, or (None, wait_seconds) if all are cooling down."""
        total = len(self.models)
        for offset in range(total):
            idx = (self._next_index + offset) % total
            candidate = self.models[idx]
            if self._cooldowns[candidate] <= now:
                self._next_index = (idx + 1) % total
                return candidate, 0.0

        earliest = min(self._cooldowns.values())
        return None, max(0.0, earliest - now)

    @staticmethod
    def _extract_error_detail(exc: APIStatusError) -> str:
        """Extract a concise upstream error message from APIStatusError."""
        body = getattr(exc, "body", None)
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if body.get("message"):
                return str(body["message"])
        msg = getattr(exc, "message", None) or str(exc)
        return str(msg)

    def chat(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        """Send a chat completion request, rotating across available free models on limits/errors."""
        if self._client is None:
            raise ValueError(
                "UnoRouter API key is required. Set UNOROUTER_API_KEY in .env or enter it in the sidebar."
            )

        rotations_this_call = 0
        last_failed_model: str | None = None
        last_error: Exception | None = None
        max_attempts = max(len(self.models) * 3, 12)
        attempts = 0
        non_rate_limit_failures_this_call = 0

        while attempts < max_attempts:
            with self._lock:
                now = time.time()
                model, wait_seconds = self._pick_next_model_locked(now)
                if model is not None:
                    if last_failed_model is not None:
                        self.rotations += 1
                        rotations_this_call += 1
                        self._log_event_locked(
                            model=model,
                            event="rotation",
                            detail=f"Rotated from {last_failed_model} to {model}",
                        )
                    self.requests_sent += 1
                    self._log_event_locked(
                        model=model,
                        event="request",
                        detail="Sending chat completion request",
                    )

            if model is None:
                # If every model in the pool failed with non-429 errors on this call
                # (e.g. invalid model IDs or network outage), surface the error immediately
                # instead of sleeping 60s on dead endpoints.
                if (
                    non_rate_limit_failures_this_call >= len(self.models)
                    and last_error is not None
                ):
                    raise last_error
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
                continue

            try:
                response = self._client.chat.completions.create(
                    model=model,
                    messages=messages,
                )
                choices = getattr(response, "choices", None) or []
                if not choices:
                    raise ValueError(f"Model {model} returned an empty response payload.")

                message = choices[0].message
                content = (
                    getattr(message, "content", None)
                    or getattr(message, "reasoning_content", None)
                    or ""
                )

                with self._lock:
                    self._models_used.add(model)

                return {
                    "content": content,
                    "model_used": model,
                    "rotations_this_call": rotations_this_call,
                }

            except RateLimitError as exc:
                last_error = exc
                detail_msg = self._extract_error_detail(exc)
                detail_lower = detail_msg.lower()
                upstream_503 = (
                    "503" in detail_lower
                    or ("provider" in detail_lower and "busy" in detail_lower)
                )
                # Some OpenAI-compatible gateways wrap upstream 5xx responses
                # in RateLimitError, or put the upstream 503 only in the body.
                # Keep that case out of the 429 cooldown/wait loop.
                if getattr(exc, "status_code", None) == 429 and not upstream_503:
                    retry_after = self._parse_retry_after(exc)
                    with self._lock:
                        self._cooldowns[model] = time.time() + retry_after
                        self.rate_limit_hits += 1
                        self._log_event_locked(
                            model=model,
                            event="rate_limit",
                            detail=f"HTTP 429 (Retry-After: {retry_after:.1f}s); cooling down",
                        )
                else:
                    cooldown = DEFAULT_COOLDOWN_SECONDS
                    non_rate_limit_failures_this_call += 1
                    with self._lock:
                        self._cooldowns[model] = time.time() + cooldown
                        self._log_event_locked(
                            model=model,
                            event="error",
                            detail=f"HTTP {getattr(exc, 'status_code', 'error')} ({detail_msg}); cooling down {int(cooldown)}s",
                        )
                last_failed_model = model
                attempts += 1

            except APIStatusError as exc:
                last_error = exc
                detail_msg = self._extract_error_detail(exc)
                if exc.status_code == 401:
                    with self._lock:
                        self._log_event_locked(
                            model=model,
                            event="error",
                            detail=f"HTTP 401 Unauthorized: {detail_msg}",
                        )
                    raise

                cooldown = DEFAULT_COOLDOWN_SECONDS
                non_rate_limit_failures_this_call += 1
                with self._lock:
                    self._cooldowns[model] = time.time() + cooldown
                    self._log_event_locked(
                        model=model,
                        event="error",
                        detail=f"HTTP {exc.status_code} ({detail_msg}); cooling down {int(cooldown)}s",
                    )
                last_failed_model = model
                attempts += 1

            except (APIConnectionError, APITimeoutError, ValueError) as exc:
                last_error = exc
                cooldown = DEFAULT_COOLDOWN_SECONDS
                non_rate_limit_failures_this_call += 1
                with self._lock:
                    self._cooldowns[model] = time.time() + cooldown
                    self._log_event_locked(
                        model=model,
                        event="error",
                        detail=f"{type(exc).__name__}: {exc}; cooling down {int(cooldown)}s",
                    )
                last_failed_model = model
                attempts += 1

            except Exception as exc:
                with self._lock:
                    self._log_event_locked(
                        model=model,
                        event="error",
                        detail=f"{type(exc).__name__}: {exc}",
                    )
                raise

        if last_error is not None:
            raise RuntimeError(
                f"Unable to complete request after {max_attempts} attempts across {len(self.models)} models: {last_error}"
            ) from last_error
        raise RuntimeError(
            f"Unable to complete request after {max_attempts} attempts across {len(self.models)} models."
        )

    def get_stats(self) -> dict[str, int]:
        """Return thread-safe aggregate metrics for the dashboard."""
        with self._lock:
            return {
                "requests_sent": self.requests_sent,
                "rate_limit_hits": self.rate_limit_hits,
                "rotations": self.rotations,
                "distinct_models_used": len(self._models_used),
            }

    def get_model_statuses(self) -> list[dict[str, Any]]:
        """Return current availability and remaining cooldown seconds for every model."""
        with self._lock:
            now = time.time()
            statuses: list[dict[str, Any]] = []
            for model in self.models:
                remaining = max(0.0, self._cooldowns.get(model, 0.0) - now)
                if remaining > 0:
                    seconds_left = math.ceil(remaining)
                    state = f"cooling down ({seconds_left}s left)"
                else:
                    seconds_left = 0
                    state = "available"
                statuses.append(
                    {
                        "Model": model,
                        "State": state,
                        "Cooldown (s)": seconds_left,
                    }
                )
            return statuses
