"""Shared Gemini client setup, structured JSON calls, and safe retry policy."""
import json
import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pydantic import ValidationError

logger = logging.getLogger("gammaai.gemini")
_USER_GEMINI_KEY: ContextVar[str | None] = ContextVar("ppt_ai_user_gemini_key", default=None)


def get_gemini_api_key() -> str | None:
    return _USER_GEMINI_KEY.get() or os.getenv("GEMINI_API_KEY")


def has_gemini_api_key() -> bool:
    return bool(get_gemini_api_key())


@contextmanager
def use_gemini_api_key(api_key: str | None):
    token = _USER_GEMINI_KEY.set(api_key)
    try:
        yield
    finally:
        _USER_GEMINI_KEY.reset(token)


def create_gemini_client(api_key: str | None = None):
    key = api_key or get_gemini_api_key()
    if not key:
        raise RuntimeError("Gemini is not configured. Add GEMINI_API_KEY to the backend environment.")
    from google import genai
    from google.genai import types

    timeout = max(1000, int(os.getenv("GEMINI_TIMEOUT_MS", "60000")))
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout))


def call_gemini_json(client, *, system_instruction: str, contents, model: str | None = None):
    from google.genai import types
    selected=model or os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    fallbacks=[value.strip() for value in os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.6-flash,gemini-3.8-flash").split(",") if value.strip()]
    candidates=list(dict.fromkeys([selected]+fallbacks))
    request={"contents":contents if isinstance(contents,str) else json.dumps(contents,ensure_ascii=False),"config":types.GenerateContentConfig(system_instruction=system_instruction,response_mime_type="application/json",temperature=0.25)}
    response=None
    for index,candidate in enumerate(candidates):
        try:
            response=client.models.generate_content(model=candidate,**request)
            if index: logger.warning("Gemini primary model unavailable; generation succeeded with fallback model %s",candidate)
            break
        except Exception as exc:
            status=getattr(exc,"status_code",None) or getattr(exc,"code",None)
            try: status=int(status)
            except (TypeError,ValueError): status=None
            if status not in {429, 500, 502, 503, 504} or index==len(candidates)-1: raise
            logger.warning("Gemini model %s returned transient HTTP %s; trying configured fallback",candidate,status)
    usage = getattr(response, "usage_metadata", None)
    if usage:
        logger.info(
            "Gemini token usage prompt=%s candidates=%s total=%s",
            getattr(usage, "prompt_token_count", None),
            getattr(usage, "candidates_token_count", None),
            getattr(usage, "total_token_count", None),
        )
    text = getattr(response, "text", None) or ""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Gemini returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Gemini JSON response must be an object")
    return payload


def is_retryable_gemini_error(exc: Exception) -> bool:
    current=exc
    visited=set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        status = getattr(current, "status_code", None) or getattr(current, "code", None)
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = None
        if status is not None and (status == 429 or 500 <= status <= 599):
            return True
        name = type(current).__name__.lower()
        message=str(current).lower()
        if isinstance(current, (ValueError, TimeoutError, ValidationError)) or any(
            marker in name or marker in message
            for marker in ("timeout", "connecterror", "connecttimeout", "connectionerror", "networkerror", "temporar")
        ):
            return True
        current=current.__cause__ or current.__context__
    return False


def retry_pause(attempt: int, *, sleep=time.sleep):
    sleep(min(4.0, 0.5 * (2 ** attempt)))
