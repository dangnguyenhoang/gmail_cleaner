"""
Giao diện web local (Flask) cho Gmail Cleaner — mở trong Google Chrome.
Tiến độ tác vụ qua /api/job/<id> (polling).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import uuid
import webbrowser
from typing import Any

from flask import Flask, jsonify, render_template, request

from gmail_cleaner import (
    DEFAULT_QUERY,
    apply_action,
    build_search_query,
    get_credentials,
    list_matching_messages,
)
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

_service: Any = None
_gemini_model: Any = None
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


def _job_new(kind: str) -> str:
    jid = uuid.uuid4().hex
    with _jobs_lock:
        _jobs[jid] = {
            "kind": kind,
            "state": "running",
            "phase": "Khởi động…",
            "percent": 0,
            "current": 0,
            "total": None,
            "error": None,
            "result": None,
        }
    return jid


def _job_update(jid: str, **kwargs: Any) -> None:
    with _jobs_lock:
        if jid in _jobs:
            _jobs[jid].update(kwargs)


def _job_finish_ok(jid: str, result: Any) -> None:
    with _jobs_lock:
        if jid in _jobs:
            _jobs[jid].update(
                {
                    "state": "done",
                    "percent": 100,
                    "phase": "Hoàn thành",
                    "result": result,
                    "error": None,
                }
            )


def _job_finish_err(jid: str, err: str) -> None:
    with _jobs_lock:
        if jid in _jobs:
            _jobs[jid].update(
                {
                    "state": "error",
                    "phase": "Lỗi",
                    "error": err,
                    "percent": None,
                }
            )


def get_gmail_service() -> Any:
    global _service
    if _service is None:
        creds = get_credentials()
        _service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return _service


def open_chrome(url: str) -> None:
    """Ưu tiên Google Chrome; nếu không có thì mở trình duyệt mặc định."""
    if platform.system() == "Darwin":
        chrome_mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if os.path.isfile(chrome_mac):
            subprocess.Popen(
                [chrome_mac, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
    for name in ("google-chrome", "chrome", "chromium", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            subprocess.Popen(
                [path, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
    webbrowser.open(url)


def _run_list_job(jid: str, q: str, max_n: int) -> None:
    def on_progress(current: int, total: int | None, message: str) -> None:
        pct: int | None
        if total is not None and total > 0:
            pct = min(99, int(100 * current / total))
        else:
            pct = min(99, current) if current else 0
        _job_update(
            jid,
            current=current,
            total=total,
            percent=pct,
            phase=message,
            state="running",
        )

    try:
        service = get_gmail_service()
        rows = list_matching_messages(service, q, max_n, progress=on_progress)

        total = len(rows)
        for i, row in enumerate(rows, start=1):
            base = row.get("content_preview") or row.get("snippet") or ""
            preview = (base or "")[:200]
            row["content_preview"] = preview

            _job_update(
                jid,
                percent=50 + int(49 * i / max(1, total)),
                phase=f"AI đang chấm điểm thư… ({i}/{total})",
                current=i,
                total=total,
                state="running",
            )
            score, reason = score_spam_with_gemini(preview)
            row["ai_spam_score"] = score
            row["ai_reason"] = reason
            row["ai_recommend_delete"] = bool(score is not None and score > 8)

        _job_finish_ok(
            jid,
            {"messages": rows, "query_used": q},
        )
    except HttpError as e:
        _job_finish_err(jid, str(e))
    except Exception as e:
        _job_finish_err(jid, str(e))


def _run_delete_job(jid: str, ids: list[str], permanent: bool) -> None:
    total = len(ids)

    def on_progress(cur: int, tot: int, message: str) -> None:
        pct = int(100 * cur / tot) if tot > 0 else 0
        _job_update(
            jid,
            current=cur,
            total=tot,
            percent=min(99, pct),
            phase=message,
            state="running",
        )

    try:
        service = get_gmail_service()
        r = apply_action(service, ids, permanent, progress=on_progress)
        _job_finish_ok(
            jid,
            {
                "ok": True,
                "success": r.success,
                "failed": r.failed,
                "errors": r.errors[:40],
            },
        )
    except Exception as e:
        _job_finish_err(jid, str(e))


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


def create_app() -> Flask:
    base = os.path.dirname(os.path.abspath(__file__))
    app = Flask(__name__, template_folder=os.path.join(base, "templates"))

    @app.route("/")
    def index() -> str:
        return render_template("index.html", default_query=DEFAULT_QUERY)

    @app.route("/api/job/<job_id>", methods=["GET"])
    def api_job_status(job_id: str) -> Any:
        with _jobs_lock:
            j = _jobs.get(job_id)
        if not j:
            return jsonify({"ok": False, "error": "Không tìm thấy tác vụ."}), 404
        return jsonify({"ok": True, **j})

    @app.route("/api/list/start", methods=["POST"])
    def api_list_start() -> Any:
        data = request.get_json(force=True, silent=True) or {}
        try:
            max_n = int(data.get("max", 50))
            if max_n < 1:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Số thư tối đa phải là số nguyên dương."}), 400
        base_q = (data.get("query") or "").strip() or DEFAULT_QUERY
        url_part = (data.get("url") or "").strip()
        q = build_search_query(base_q, url_part if url_part else None)
        jid = _job_new("list")
        t = threading.Thread(target=_run_list_job, args=(jid, q, max_n), daemon=True)
        t.start()
        return jsonify({"ok": True, "job_id": jid})

    @app.route("/api/list", methods=["POST"])
    def api_list_sync() -> Any:
        """Tương thích: không có thanh tiến độ (chờ đến khi xong)."""
        data = request.get_json(force=True, silent=True) or {}
        try:
            max_n = int(data.get("max", 50))
            if max_n < 1:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Số thư tối đa phải là số nguyên dương."}), 400
        base_q = (data.get("query") or "").strip() or DEFAULT_QUERY
        url_part = (data.get("url") or "").strip()
        q = build_search_query(base_q, url_part if url_part else None)
        try:
            service = get_gmail_service()
            rows = list_matching_messages(service, q, max_n)
        except HttpError as e:
            return jsonify({"ok": False, "error": str(e)}), 502
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
        return jsonify({"ok": True, "query_used": q, "messages": rows})

    @app.route("/api/delete/start", methods=["POST"])
    def api_delete_start() -> Any:
        data = request.get_json(force=True, silent=True) or {}
        ids = data.get("ids")
        if not ids or not isinstance(ids, list):
            return jsonify({"ok": False, "error": "Thiếu danh sách ids."}), 400
        clean = [m for m in ids if isinstance(m, str)]
        if not clean:
            return jsonify({"ok": False, "error": "Danh sách ids không hợp lệ."}), 400
        permanent = bool(data.get("permanent"))
        jid = _job_new("delete")
        t = threading.Thread(target=_run_delete_job, args=(jid, clean, permanent), daemon=True)
        t.start()
        return jsonify({"ok": True, "job_id": jid})

    @app.route("/api/delete", methods=["POST"])
    def api_delete_sync() -> Any:
        data = request.get_json(force=True, silent=True) or {}
        ids = data.get("ids")
        if not ids or not isinstance(ids, list):
            return jsonify({"ok": False, "error": "Thiếu danh sách ids."}), 400
        permanent = bool(data.get("permanent"))
        try:
            service = get_gmail_service()
            r = apply_action(service, [m for m in ids if isinstance(m, str)], permanent)
            return jsonify(
                {
                    "ok": True,
                    "success": r.success,
                    "failed": r.failed,
                    "errors": r.errors[:50],
                }
            )
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500

    return app


def run_web_server(port: int = 8754) -> None:
    app = create_app()
    url = f"http://127.0.0.1:{port}/"

    def _open() -> None:
        import time

        time.sleep(0.6)
        print(f"Mở trình duyệt: {url}", flush=True)
        open_chrome(url)

    threading.Thread(target=_open, daemon=True).start()
    print(
        f"Gmail Cleaner Web: {url}\nNhấn Ctrl+C để dừng server.",
        flush=True,
    )
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
    except OSError as e:
        print(f"Không khởi động được cổng {port}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    run_web_server()
