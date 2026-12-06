import base64
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app import generation, image_service
from app.ai_client import call_gemini_json, create_gemini_client, is_retryable_gemini_error
from app.ai_client import get_gemini_api_key, use_gemini_api_key
from app.celery_app import enqueue_generation
from app.error_messages import generation_error_message
from app.schemas import GenerateRequest


def _png_bytes():
    output=BytesIO(); Image.new("RGB",(80,45),(30,80,150)).save(output,format="PNG")
    return output.getvalue()


def test_gemini_missing_key_is_explicit(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY",raising=False)
    with pytest.raises(RuntimeError,match="GEMINI_API_KEY"):
        create_gemini_client()


def test_gemini_503_uses_configured_fallback_model(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL","primary-model")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS","backup-one,backup-two")
    class Overloaded(Exception): status_code=503
    class Models:
        def __init__(self): self.calls=[]
        def generate_content(self,model,**kwargs):
            self.calls.append(model)
            if model=="primary-model": raise Overloaded("busy")
            return type("Response",(),{"text":'{"ok":true}',"usage_metadata":None})()
    models=Models(); result=call_gemini_json(type("Client",(),{"models":models})(),system_instruction="JSON",contents={"test":True})
    assert result=={"ok":True}
    assert models.calls==["primary-model","backup-one"]


def test_gemini_rate_limited_fallback_tries_next_configured_model(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL","primary-model")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS","backup-one,backup-two")
    class ProviderError(Exception):
        def __init__(self,status_code): self.status_code=status_code
    class Models:
        def __init__(self): self.calls=[]
        def generate_content(self,model,**kwargs):
            self.calls.append(model)
            if model=="primary-model": raise ProviderError(503)
            if model=="backup-one": raise ProviderError(429)
            return type("Response",(),{"text":'{"ok":true}',"usage_metadata":None})()
    models=Models()
    result=call_gemini_json(type("Client",(),{"models":models})(),system_instruction="JSON",contents={"test":True})
    assert result=={"ok":True}
    assert models.calls==["primary-model","backup-one","backup-two"]


def test_gemini_structured_generation_retries_invalid_json(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY","test-key-only")
    monkeypatch.setattr(generation,"create_gemini_client",lambda:object())
    calls={"count":0}
    def fake_call(*args,**kwargs):
        calls["count"]+=1
        if calls["count"]==1: raise ValueError("invalid JSON")
        count=kwargs["contents"]["slide_count"]
        return {"slides":[{"title":f"Slide {i+1}","body":"Validated model text","bullets":["A concise idea"]} for i in range(count)]}
    monkeypatch.setattr(generation,"call_gemini_json",fake_call)
    monkeypatch.setattr(generation,"retry_pause",lambda *_args,**_kwargs:None)
    result=generation.content_agent({"request":GenerateRequest(prompt="Explain safe AI adoption",slide_count=4).model_dump(),"outline":["Title","Risks","Controls","Conclusion"]})
    assert calls["count"]==2
    assert len(result["slides"])==4
    assert result["slides"][0]["body"]=="Validated model text"


def test_gemini_outline_retries_wrong_slide_count(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY","test-key-only")
    result=generation.outline_agent({"analysis":{"slide_count":4,"topic":"Responsible AI"}})
    assert len(result["outline"])==4
    assert result["progress"][-1]=="Outline built locally (no Gemini call)"


def test_user_gemini_key_context_overrides_global_key_and_restores(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY","server-key")
    assert get_gemini_api_key()=="server-key"
    with use_gemini_api_key("account-key"):
        assert get_gemini_api_key()=="account-key"
    assert get_gemini_api_key()=="server-key"


def test_gemini_rate_limit_retries_and_auth_error_does_not(monkeypatch):
    class RateLimited(Exception): status_code=429
    class Unauthorized(Exception): status_code=401
    class ProviderTimeout(TimeoutError): pass
    assert is_retryable_gemini_error(RateLimited())
    assert is_retryable_gemini_error(ProviderTimeout())
    assert not is_retryable_gemini_error(Unauthorized())


def test_wrapped_gemini_connection_failure_is_retryable_and_explained():
    try:
        try: raise httpx.ConnectError("[Errno 11001] getaddrinfo failed")
        except httpx.ConnectError as network_error: raise RuntimeError("Gemini structured response failed") from network_error
    except RuntimeError as exc:
        assert is_retryable_gemini_error(exc)
        assert "DNS failure" in generation_error_message(exc)


def test_gemini_overload_error_explains_retry_after_fallbacks():
    class Overloaded(Exception): status_code=503
    try:
        try: raise Overloaded("busy")
        except Overloaded as provider_error: raise RuntimeError("Gemini structured response failed") from provider_error
    except RuntimeError as exc:
        assert "temporarily overloaded" in generation_error_message(exc)


def test_generation_error_message_explains_wrapped_network_failure():
    try:
        try: raise httpx.ConnectError("DNS unavailable")
        except httpx.ConnectError as network_error: raise RuntimeError("Gemini structured response failed") from network_error
    except RuntimeError as exc:
        assert "DNS failure" in generation_error_message(exc)


def test_local_queue_is_default_and_auto_falls_back_if_celery_is_missing(monkeypatch):
    monkeypatch.delenv("JOB_QUEUE_MODE",raising=False)
    assert enqueue_generation("job-1")=="local"
    monkeypatch.setenv("JOB_QUEUE_MODE","auto")
    assert enqueue_generation("job-2")=="local"
    monkeypatch.setenv("JOB_QUEUE_MODE","celery")
    with pytest.raises(RuntimeError,match="Celery/Redis"):
        enqueue_generation("job-3")


def test_missing_image_provider_never_returns_a_fake_visual(monkeypatch):
    for name in ("UNSPLASH_ACCESS_KEY","PEXELS_API_KEY","GEMINI_API_KEY"):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv("IMAGE_PROVIDER","auto")
    assert image_service.image_for_slide("A city data center") is None


def test_pexels_search_download_validates_and_attributes_photo(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER","pexels")
    monkeypatch.setenv("PEXELS_API_KEY","test-key-only")
    photo={"id":42,"url":"https://www.pexels.com/photo/42/","photographer":"A Photographer","photographer_url":"https://www.pexels.com/@photo","src":{"landscape":"https://images.pexels.com/photos/42/sample.jpeg"}}
    class Result:
        def __init__(self,content=b"",body=None): self.content=content; self.body=body
        def raise_for_status(self): pass
        def json(self): return self.body
    def fake_get(url,**kwargs):
        if url=="https://api.pexels.com/v1/search": return Result(body={"photos":[photo]})
        assert url==photo["src"]["landscape"]
        return Result(content=_png_bytes())
    monkeypatch.setattr(image_service.httpx,"get",fake_get)
    class StreamResult(Result):
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def iter_bytes(self): yield self.content
    monkeypatch.setattr(image_service.httpx,"stream",lambda method,url,**kwargs: StreamResult(content=_png_bytes()))
    used=set(); result=image_service.image_for_slide("A data center",used)
    assert result and result[0].startswith(b"\x89PNG")
    assert result[1]["photographer"]=="A Photographer"
    assert used=={42}
    assert image_service.image_for_slide("A data center",used) is None


def test_unsplash_search_embeds_photo_and_tracks_attribution(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER","unsplash")
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY","test-key-only")
    photo={"id":"photo-1","urls":{"regular":"https://images.unsplash.com/photo-1?auto=format"},"links":{"html":"https://unsplash.com/photos/photo-1","download_location":"https://api.unsplash.com/photos/photo-1/download"},"user":{"name":"A Photographer","links":{"html":"https://unsplash.com/@photographer"}}}
    class Result:
        def __init__(self,content=b"",body=None): self.content=content; self.body=body
        def raise_for_status(self): pass
        def json(self): return self.body
    calls=[]
    def fake_get(url,**kwargs):
        calls.append(url)
        if url.endswith("search/photos"): return Result(body={"results":[photo]})
        if url.endswith("/download"): return Result(body={})
        raise AssertionError(f"Unexpected request {url}")
    class StreamResult(Result):
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def iter_bytes(self): yield self.content
    monkeypatch.setattr(image_service.httpx,"get",fake_get)
    monkeypatch.setattr(image_service.httpx,"stream",lambda method,url,**kwargs: StreamResult(content=_png_bytes()))
    result=image_service.image_for_slide("A modern office")
    assert result and result[1]["provider"]=="Unsplash"
    assert result[1]["photographer"]=="A Photographer"
    assert "utm_source=ppt_ai" in result[1]["photo_url"]
    assert calls==["https://api.unsplash.com/search/photos","https://api.unsplash.com/photos/photo-1/download"]


def test_gemini_image_generation_parses_and_normalizes_output(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER","gemini")
    monkeypatch.setenv("GEMINI_API_KEY","test-key-only")
    payload={"output_image":{"data":base64.b64encode(_png_bytes()).decode("ascii")}}
    class Result:
        def raise_for_status(self): pass
        def json(self): return payload
    def fake_post(url,**kwargs):
        assert url.endswith("/v1beta/interactions")
        assert kwargs["json"]["response_format"]["aspect_ratio"]=="16:9"
        return Result()
    monkeypatch.setattr(image_service.httpx,"post",fake_post)
    image=image_service.image_for_slide("Healthcare team reviewing a scan")
    assert image and image[0].startswith(b"\x89PNG")
    assert image[1]["provider"]=="Gemini"


def test_invalid_remote_image_data_is_rejected():
    with pytest.raises(ValueError,match="invalid image"):
        image_service._normalize_image(b"not an image")



