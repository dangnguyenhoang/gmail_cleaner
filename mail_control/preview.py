"""Trích nội dung text/HTML từ payload Gmail để preview."""

from __future__ import annotations

import base64
import re
from typing import Any


def header_value(headers: list[dict[str, str]], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "") or ""
    return ""


def _decode_body_data(data: str) -> str:
    if not data:
        return ""
    try:
        padded = data + "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def extract_text_from_payload(payload: dict[str, Any]) -> str:
    if not payload:
        return ""
    mime = (payload.get("mimeType") or "").lower()
    body_data = _decode_body_data((payload.get("body") or {}).get("data") or "")

    if mime.startswith("text/plain") and body_data.strip():
        return body_data

    parts = payload.get("parts") or []
    chunks: list[str] = []
    for part in parts:
        txt = extract_text_from_payload(part)
        if txt:
            chunks.append(txt)

    if chunks:
        return "\n".join(chunks)

    if mime.startswith("text/html") and body_data:
        no_tag = re.sub(r"<[^>]+>", " ", body_data)
        return re.sub(r"\s+", " ", no_tag).strip()

    return body_data


def clean_preview_text(text: str, max_len: int = 200) -> str:
    one_line = re.sub(r"\s+", " ", (text or "")).strip()
    return one_line[:max_len]
