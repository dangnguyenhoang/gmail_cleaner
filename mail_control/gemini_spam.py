"""Chấm điểm spam tùy chọn bằng Gemini (giao diện web)."""

from __future__ import annotations

import json
import os
import re
from typing import Any


def _extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


_gemini_model: Any = None


def _get_gemini_model() -> tuple[Any | None, str | None]:
    global _gemini_model
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        return None, "Thiếu API key Gemini (set GEMINI_API_KEY hoặc GOOGLE_API_KEY)."
    if _gemini_model is not None:
        return _gemini_model, None
    try:
        import google.generativeai as genai

        genai.configure(api_key=api_key)
        _gemini_model = genai.GenerativeModel("gemini-1.5-flash")
        return _gemini_model, None
    except Exception as e:
        return None, f"Không khởi tạo được Gemini: {e}"


def score_spam_with_gemini(content_200: str) -> tuple[int | None, str]:
    model, err = _get_gemini_model()
    if err:
        return None, err
    preview = (content_200 or "").strip()[:200]
    if not preview:
        return 1, "Nội dung trống hoặc quá ngắn."

    prompt = (
        "Bạn là bộ lọc email rác. Chỉ trả về JSON hợp lệ không giải thích thêm. "
        "Schema: {\"score\": <int 1-10>, \"reason\": <string tiếng Việt ngắn>}\n"
        "Ý nghĩa: 1 là rất sạch, 10 là rất rác/phishing.\n"
        f"Nội dung email (200 ký tự đầu): {preview}"
    )

    try:
        resp = model.generate_content(prompt)
        text = (getattr(resp, "text", None) or "").strip()
        data = _extract_json_object(text) or {}
        score = data.get("score")
        reason = (data.get("reason") or "").strip()

        if not isinstance(score, int):
            score_match = re.search(r"\b(10|[1-9])\b", text)
            score = int(score_match.group(1)) if score_match else None
        if score is None:
            return None, "Gemini không trả về score hợp lệ."

        score = max(1, min(10, int(score)))
        if not reason:
            reason = "Gemini không cung cấp lý do chi tiết."
        return score, reason
    except Exception as e:
        return None, f"Lỗi Gemini: {e}"
