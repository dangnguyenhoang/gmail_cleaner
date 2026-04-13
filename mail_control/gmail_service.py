"""Thao tác Gmail API: liệt kê thư, trash, xóa."""

from __future__ import annotations

import logging
from typing import Any, Callable

from googleapiclient.errors import HttpError

from mail_control.domain import ApplyActionResult
from mail_control.preview import clean_preview_text, extract_text_from_payload, header_value

logger = logging.getLogger(__name__)


def list_matching_messages(
    service: Any,
    query: str,
    max_results: int | None,
    progress: Callable[[int, int | None, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Trả về danh sách {id, subject, from, snippet, internalDate, content_preview}."""
    out: list[dict[str, Any]] = []
    if progress:
        progress(0, max_results, "Đang tìm thư khớp truy vấn…")
    page_token: str | None = None
    while True:
        req: dict[str, Any] = {
            "userId": "me",
            "q": query,
            "includeSpamTrash": True,
            "maxResults": 500 if max_results is None else min(500, max_results - len(out)),
        }
        if page_token:
            req["pageToken"] = page_token
        resp = service.users().messages().list(**req).execute()
        for m in resp.get("messages", []):
            mid = m["id"]
            try:
                msg = (
                    service.users()
                    .messages()
                    .get(
                        userId="me",
                        id=mid,
                        format="full",
                    )
                    .execute()
                )
            except HttpError as e:
                if e.resp is not None and e.resp.status == 404:
                    continue
                raise
            payload = msg.get("payload", {})
            hlist = payload.get("headers", [])
            raw_text = extract_text_from_payload(payload)
            preview_200 = clean_preview_text(raw_text, max_len=200)
            if not preview_200:
                preview_200 = clean_preview_text(msg.get("snippet") or "", max_len=200)
            out.append(
                {
                    "id": mid,
                    "subject": header_value(hlist, "Subject") or "(Không tiêu đề)",
                    "from": header_value(hlist, "From") or "(Không rõ)",
                    "snippet": (msg.get("snippet") or "").replace("\n", " "),
                    "content_preview": preview_200,
                    "internalDate": msg.get("internalDate") or "",
                }
            )
            if progress:
                progress(
                    len(out),
                    max_results,
                    f"Đang tải chi tiết thư… ({len(out)}"
                    + (f"/{max_results}" if max_results is not None else "")
                    + ")",
                )
            if max_results is not None and len(out) >= max_results:
                return out
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
        if max_results is not None and len(out) >= max_results:
            break
    return out


def apply_action(
    service: Any,
    message_ids: list[str],
    permanent: bool,
    progress: Callable[[int, int, str], None] | None = None,
    *,
    log_each: bool = True,
) -> ApplyActionResult:
    """
    log_each: ghi log từng thư (CLI). Trong worker có thể tắt để giảm noise.
    """
    total = len(message_ids)
    errors: list[str] = []
    success = 0
    for i, mid in enumerate(message_ids):
        if progress:
            progress(
                i + 1,
                total,
                ("Xóa vĩnh viễn" if permanent else "Chuyển thùng rác")
                + f" — {i + 1}/{total}",
            )
        try:
            if permanent:
                service.users().messages().delete(userId="me", id=mid).execute()
                if log_each:
                    logger.info("Đã xóa vĩnh viễn: %s", mid)
            else:
                service.users().messages().trash(userId="me", id=mid).execute()
                if log_each:
                    logger.info("Đã chuyển vào thùng rác: %s", mid)
            success += 1
        except HttpError as e:
            line = f"{mid}: {e}"
            errors.append(line)
            logger.warning("%s", line)
    return ApplyActionResult(success=success, failed=total - success, errors=errors)
