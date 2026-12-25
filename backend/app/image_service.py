"""Optional, attribution-aware slide image search and generation providers."""
import base64
import io
import os
import re
from html import unescape
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError
from .ai_client import get_gemini_api_key

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_EDGE = 1600


def _unsplash_image(description: str, used_ids: set[str]) -> tuple[bytes, dict[str, str]] | None:
    """Search Unsplash and fetch one landscape photo with required attribution."""
    key = os.getenv("UNSPLASH_ACCESS_KEY")
    if not key:
        return None
    response = httpx.get(
        "https://api.unsplash.com/search/photos",
        headers={"Authorization": f"Client-ID {key}"},
        params={"query": description[:180], "per_page": 8, "orientation": "landscape"},
        timeout=15,
    )
    response.raise_for_status()
    photos = response.json().get("results", [])
    photo = next((item for item in photos if str(item.get("id", "")) not in used_ids), None)
    if not photo:
        return None
    photo_id = str(photo.get("id", ""))
    urls = photo.get("urls", {})
    image_url = urls.get("regular") or urls.get("small")
    parsed = urlparse(image_url or "")
    if parsed.scheme != "https" or parsed.hostname != "images.unsplash.com" or parsed.username or parsed.password:
        raise ValueError("Unsplash returned an untrusted image URL")
    links = photo.get("links", {})
    download_location = links.get("download_location")
    if download_location:
        download_parsed = urlparse(download_location)
        if download_parsed.scheme != "https" or download_parsed.hostname != "api.unsplash.com":
            raise ValueError("Unsplash returned an untrusted download tracking URL")
        # Unsplash requires this event when a photo is used as a downloaded asset.
        tracked = httpx.get(download_location, headers={"Authorization": f"Client-ID {key}"}, timeout=15)
        tracked.raise_for_status()
    with httpx.stream("GET", image_url, timeout=20, follow_redirects=False) as download:
        download.raise_for_status()
        chunks = []
        total = 0
        for chunk in download.iter_bytes():
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                raise ValueError("Image provider returned an image larger than 5 MB")
            chunks.append(chunk)
    profile = (photo.get("user") or {}).get("links", {}).get("html", "https://unsplash.com")
    parsed_profile = urlparse(profile)
    if parsed_profile.scheme != "https" or parsed_profile.hostname not in {"unsplash.com", "www.unsplash.com"}:
        profile = "https://unsplash.com"
    photo_page = (links.get("html") or "https://unsplash.com").split("?")[0]
    parsed_page = urlparse(photo_page)
    if parsed_page.scheme != "https" or parsed_page.hostname not in {"unsplash.com", "www.unsplash.com"}:
        photo_page = "https://unsplash.com"
    separator = "&" if "?" in photo_page else "?"
    return _normalize_image(b"".join(chunks)), {
        "provider": "Unsplash",
        "provider_id": photo_id,
        "photo_url": f"{photo_page}{separator}utm_source=ppt_ai&utm_medium=referral",
        "photographer": str((photo.get("user") or {}).get("name", "Unsplash contributor")),
        "photographer_url": f"{profile}?utm_source=ppt_ai&utm_medium=referral",
    }


def _normalize_image(raw: bytes) -> bytes:
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Image is empty or larger than 5 MB")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ValueError("Image provider returned an unsupported format")
            if source.width <= 0 or source.height <= 0 or source.width * source.height > 40000000:
                raise ValueError("Image provider returned an image with too many pixels")
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            result = io.BytesIO()
            image.save(result, format="PNG", optimize=True)
            return result.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Image provider returned invalid image data") from exc


def _pexels_image(description: str, used_ids: set[int]) -> tuple[bytes, dict[str, str]] | None:
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return None
    response = httpx.get(
        "https://api.pexels.com/v1/search",
        headers={"Authorization": key},
        params={"query": description[:200], "per_page": 8, "orientation": "landscape"},
        timeout=15,
    )
    response.raise_for_status()
    photos = response.json().get("photos", [])
    photo = next((item for item in photos if item.get("id") not in used_ids), None)
    if not photo:
        return None
    image_url = photo.get("src", {}).get("landscape") or photo.get("src", {}).get("large")
    parsed = urlparse(image_url or "")
    if parsed.scheme != "https" or parsed.hostname != "images.pexels.com" or parsed.username or parsed.password:
        raise ValueError("Pexels returned an untrusted image URL")
    with httpx.stream("GET", image_url, timeout=20, follow_redirects=False) as download:
        download.raise_for_status()
        chunks = []
        total = 0
        for chunk in download.iter_bytes():
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                raise ValueError("Image provider returned an image larger than 5 MB")
            chunks.append(chunk)
    image = _normalize_image(b"".join(chunks))
    source = {
        "provider": "Pexels",
        "provider_id": str(photo.get("id", "")),
        "photo_url": str(photo.get("url", "")),
        "photographer": str(photo.get("photographer", "Pexels contributor")),
        "photographer_url": str(photo.get("photographer_url", "https://www.pexels.com")),
    }
    return image, source


def _gemini_image(description: str) -> tuple[bytes, dict[str, str]] | None:
    key = get_gemini_api_key()
    if not key:
        return None
    response = httpx.post(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "model": os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image"),
            "input": f"Create a polished editorial presentation image, landscape 16:9, no text or labels: {description[:700]}",
            "response_format": {"type": "image", "mime_type": "image/png", "aspect_ratio": "16:9"},
        },
        timeout=90,
    )
    response.raise_for_status()
    body = response.json()
    output = body.get("output_image") or {}
    encoded = output.get("data") if isinstance(output, dict) else None
    if not encoded:
        for step in body.get("steps", []):
            for item in step.get("content", []):
                if item.get("type") == "image" and item.get("data"):
                    encoded = item["data"]
                    break
            if encoded:
                break
    if not encoded:
        return None
    raw = base64.b64decode(encoded, validate=True)
    return _normalize_image(raw), {"provider": "Gemini", "photo_url": "", "photographer": "AI-generated image", "photographer_url": ""}


def _commons_image(description: str) -> tuple[bytes, dict[str, str]] | None:
    """Find a freely licensed Commons image and keep its attribution."""
    response = httpx.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "generator": "search", "gsrsearch": f"filetype:bitmap {description[:160]}",
            "gsrnamespace": 6, "gsrlimit": 8, "prop": "imageinfo", "iiprop": "url|extmetadata",
            "iiurlwidth": MAX_IMAGE_EDGE, "format": "json", "formatversion": 2,
        },
        headers={"User-Agent": "SlideAI/1.0 (presentation image search)"},
        timeout=20,
    )
    response.raise_for_status()
    pages = (response.json().get("query") or {}).get("pages", [])
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        image_url = info.get("thumburl") or info.get("url")
        parsed = urlparse(image_url or "")
        if parsed.scheme != "https" or parsed.hostname not in {"upload.wikimedia.org", "thumb.wikimedia.org"}:
            continue
        metadata = info.get("extmetadata") or {}
        license_name = metadata.get("LicenseShortName", {}).get("value", "")
        license_url = metadata.get("LicenseUrl", {}).get("value", "")
        if not license_name or not license_url:
            continue
        artist_html = metadata.get("Artist", {}).get("value", "")
        artist = unescape(re.sub(r"<[^>]*>", " ", artist_html))
        artist = " ".join(artist.split())[:160] or "Wikimedia Commons contributor"
        title = page.get("title", "Wikimedia Commons image")
        file_url = "https://commons.wikimedia.org/wiki/" + title.replace(" ", "_")
        with httpx.stream("GET", image_url, timeout=25, follow_redirects=False) as download:
            download.raise_for_status()
            chunks = []
            total = 0
            for chunk in download.iter_bytes():
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    chunks = []
                    break
                chunks.append(chunk)
        if not chunks:
            continue
        try:
            content = _normalize_image(b"".join(chunks))
        except ValueError:
            continue
        return content, {
            "provider": "Wikimedia Commons", "photo_url": file_url,
            "photographer": artist, "license": license_name, "license_url": license_url,
        }
    return None


def image_for_slide(description: str, used_pexels_ids: set[int] | None = None) -> tuple[bytes, dict[str, str]] | None:
    """Resolve one real image; never return a placeholder as if generated."""
    provider = os.getenv("IMAGE_PROVIDER", "auto").strip().lower()
    if provider not in {"auto", "none", "unsplash", "pexels", "gemini"}:
        raise ValueError("IMAGE_PROVIDER must be auto, none, unsplash, pexels, or gemini")
    if provider == "none":
        return None
    used = used_pexels_ids if used_pexels_ids is not None else set()
    configured = []
    if provider in {"auto", "unsplash"} and os.getenv("UNSPLASH_ACCESS_KEY"):
        configured.append("unsplash")
    if provider in {"auto", "pexels"} and os.getenv("PEXELS_API_KEY"):
        configured.append("pexels")
    # Auto mode uses photo search. Gemini image generation is opt-in because
    # image models do not include free API usage.
    if provider == "gemini":
        if get_gemini_api_key():
            configured.append("gemini")
    for name in configured:
        try:
            result = _unsplash_image(description, {str(value) for value in used}) if name == "unsplash" else _pexels_image(description, used) if name == "pexels" else _gemini_image(description)
            if result:
                if name == "unsplash" and result[1].get("provider_id"):
                    used.add(result[1]["provider_id"])
                if name == "pexels" and result[1].get("provider_id", "").isdigit():
                    used.add(int(result[1]["provider_id"]))
                return result
        except (httpx.HTTPError, ValueError, OSError):
            if provider != "auto":
                raise
            continue
    if provider == "auto":
        try:
            return _commons_image(description)
        except (httpx.HTTPError, ValueError, OSError):
            return None
    return None

