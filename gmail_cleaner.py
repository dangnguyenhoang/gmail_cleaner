#!/usr/bin/env python3
"""
Gmail cleaner: tìm thư spam / noreply / promotions, liệt kê để xác nhận, rồi xóa hoặc chuyển thùng rác.
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Đọc/sửa thư (liệt kê, thùng rác, xóa vĩnh viễn)
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

# Truy vấn Gmail: thư trong Spam HOẶC người gửi chứa noreply / promotions
DEFAULT_QUERY = "in:spam OR from:noreply OR from:promotions"

CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.json"


def build_search_query(base_query: str, url_filter: str | None) -> str:
    """
    Ghép truy vấn Gmail: nếu có url_filter, thêm điều kiện AND để tìm thư có chứa chuỗi URL
    (Gmail tìm trong nội dung/thư khi dùng cụm trong ngoặc kép).
    """
    b = (base_query or "").strip() or DEFAULT_QUERY
    u = (url_filter or "").strip()
    if not u:
        return b
    u_safe = u.replace('"', " ").strip()
    if not u_safe:
        return b
    return f'({b}) AND "{u_safe}"'


def get_credentials() -> Credentials:
    creds: Credentials | None = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                print(
                    f"Không tìm thấy {CREDENTIALS_FILE}. "
                    "Tải file OAuth từ Google Cloud Console và đặt cùng thư mục với script.",
                    file=sys.stderr,
                )
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return creds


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


def _extract_text_from_payload(payload: dict[str, Any]) -> str:
    if not payload:
        return ""
    mime = (payload.get("mimeType") or "").lower()
    body_data = _decode_body_data((payload.get("body") or {}).get("data") or "")

    if mime.startswith("text/plain") and body_data.strip():
        return body_data

    parts = payload.get("parts") or []
    chunks: list[str] = []
    for part in parts:
        txt = _extract_text_from_payload(part)
        if txt:
            chunks.append(txt)

    if chunks:
        return "\n".join(chunks)

    if mime.startswith("text/html") and body_data:
        no_tag = re.sub(r"<[^>]+>", " ", body_data)
        return re.sub(r"\s+", " ", no_tag).strip()

    return body_data


def _clean_preview_text(text: str, max_len: int = 200) -> str:
    one_line = re.sub(r"\s+", " ", (text or "")).strip()
    return one_line[:max_len]


def list_matching_messages(
    service: Any,
    query: str,
    max_results: int | None,
    progress: Callable[[int, int | None, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Trả về danh sách {id, subject, from, snippet, internalDate}.

    progress(current, total, message): gọi khi tiến độ thay đổi (total = max_results hoặc None).
    """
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
                # Thư có thể đã bị xóa/di chuyển giữa lúc list và get (404).
                if e.resp is not None and e.resp.status == 404:
                    continue
                raise
            payload = msg.get("payload", {})
            hlist = payload.get("headers", [])
            raw_text = _extract_text_from_payload(payload)
            preview_200 = _clean_preview_text(raw_text, max_len=200)
            if not preview_200:
                preview_200 = _clean_preview_text(msg.get("snippet") or "", max_len=200)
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


def print_messages(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("Không có thư nào khớp điều kiện.")
        return
    w = len(str(len(rows)))
    for i, r in enumerate(rows, start=1):
        print(f"[{i:{w}}] id={r['id']}")
        print(f"     Từ: {r['from']}")
        print(f"     Tiêu đề: {r['subject']}")
        if r.get("snippet"):
            print(f"     Trích: {r['snippet'][:200]}{'…' if len(r['snippet']) > 200 else ''}")
        print()


def parse_selection(s: str, n: int) -> list[int] | None:
    s = s.strip().lower()
    if s in ("q", "quit", "exit"):
        return None
    if s in ("all", "a", "*"):
        return list(range(n))
    indices: list[int] = []
    for part in s.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                start, end = int(a), int(b)
            except ValueError:
                print("Số không hợp lệ.")
                return []
            for j in range(start, end + 1):
                if 1 <= j <= n:
                    indices.append(j - 1)
        else:
            try:
                j = int(part)
            except ValueError:
                print("Số không hợp lệ.")
                return []
            if 1 <= j <= n:
                indices.append(j - 1)
    # unique, preserve order
    seen: set[int] = set()
    uniq: list[int] = []
    for i in indices:
        if i not in seen:
            seen.add(i)
            uniq.append(i)
    return uniq


@dataclass(frozen=True)
class ApplyActionResult:
    """Kết quả xử lý từng thư (trash / xóa vĩnh viễn)."""

    success: int
    failed: int
    errors: list[str]


def apply_action(
    service: Any,
    message_ids: list[str],
    permanent: bool,
    progress: Callable[[int, int, str], None] | None = None,
) -> ApplyActionResult:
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
                print(f"Đã xóa vĩnh viễn: {mid}")
            else:
                service.users().messages().trash(userId="me", id=mid).execute()
                print(f"Đã chuyển vào thùng rác: {mid}")
            success += 1
        except HttpError as e:
            line = f"{mid}: {e}"
            errors.append(line)
            print(line, file=sys.stderr)
    return ApplyActionResult(success=success, failed=total - success, errors=errors)


def run_cli(args: argparse.Namespace) -> None:
    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)

    print("Đang tìm thư khớp truy vấn…")
    print(f"Truy vấn: {args.query}\n")
    try:
        rows = list_matching_messages(service, args.query, args.max)
    except HttpError as e:
        print(f"Lỗi API: {e}", file=sys.stderr)
        sys.exit(1)

    print_messages(rows)
    if not rows:
        return

    print("Nhập số thứ tự cần xử lý (ví dụ: 1,3,5 hoặc 1-5), hoặc 'all' cho tất cả, 'q' để thoát.")
    sel_raw = input("Lựa chọn: ").strip()
    picked = parse_selection(sel_raw, len(rows))
    if picked is None:
        print("Đã hủy.")
        return
    if not picked:
        print("Không có mục nào được chọn.")
        return

    print("\nHành động:")
    print("  1 — Chuyển vào thùng rác (có thể khôi phục)")
    print("  2 — Xóa vĩnh viễn (không qua thùng rác, không hoàn tác qua Gmail web đơn giản)")
    act = input("Chọn 1 hoặc 2: ").strip()
    permanent = act == "2"
    if act not in ("1", "2"):
        print("Hủy: cần chọn 1 hoặc 2.")
        return

    ids = [rows[i]["id"] for i in picked]
    print(f"\nSẽ xử lý {len(ids)} thư.")
    if not args.yes:
        ok = input("Gõ YES để xác nhận: ").strip()
        if ok.upper() != "YES":
            print("Đã hủy.")
            return

    r = apply_action(service, ids, permanent=permanent)
    print(f"Kết quả: {r.success} thư đã xử lý, {r.failed} lỗi.")
    if r.errors:
        print("Chi tiết lỗi (một phần):", file=sys.stderr)
        for line in r.errors[:15]:
            print(line, file=sys.stderr)
    print("Xong.")


def run_gui() -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    print(
        "Đang mở giao diện… Nếu không thấy cửa sổ, hãy thu nhỏ terminal hoặc dùng Mission Control.",
        flush=True,
    )

    state: dict[str, Any] = {"service": None, "rows": []}

    root = tk.Tk()
    root.title("Gmail Cleaner")
    root.minsize(520, 420)

    def _bring_to_front() -> None:
        try:
            root.lift()
            root.attributes("-topmost", True)
            root.after(200, lambda: root.attributes("-topmost", False))
            root.focus_force()
        except tk.TclError:
            pass

    root.after(0, _bring_to_front)

    frm = ttk.Frame(root, padding=10)
    frm.grid(row=0, column=0, sticky="nsew")
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    frm.columnconfigure(1, weight=1)

    ttk.Label(frm, text="Truy vấn Gmail:").grid(row=0, column=0, sticky="nw")
    query_var = tk.StringVar(value=DEFAULT_QUERY)
    q_entry = ttk.Entry(frm, textvariable=query_var, width=56)
    q_entry.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 6))

    ttk.Label(frm, text="Số thư tối đa (quét / xử lý theo lô):").grid(row=1, column=0, sticky="w")
    max_var = tk.StringVar(value="50")
    max_spin = ttk.Spinbox(frm, from_=1, to=99999, textvariable=max_var, width=12)
    max_spin.grid(row=1, column=1, sticky="w", pady=(0, 6))
    ttk.Label(frm, text="(chỉ lấy từng đó thư khớp truy vấn)").grid(row=1, column=2, sticky="w")

    btn_load = ttk.Button(frm, text="Tải danh sách")
    btn_load.grid(row=2, column=0, columnspan=3, sticky="w", pady=(0, 8))

    list_frame = ttk.Frame(frm)
    list_frame.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(0, 8))
    frm.rowconfigure(3, weight=1)
    list_frame.columnconfigure(0, weight=1)
    list_frame.rowconfigure(0, weight=1)

    scroll = ttk.Scrollbar(list_frame)
    scroll.grid(row=0, column=1, sticky="ns")
    lb = tk.Listbox(list_frame, selectmode=tk.EXTENDED, yscrollcommand=scroll.set, height=14)
    lb.grid(row=0, column=0, sticky="nsew")
    scroll.config(command=lb.yview)

    btn_bar = ttk.Frame(frm)
    btn_bar.grid(row=4, column=0, columnspan=3, sticky="ew")
    ttk.Button(btn_bar, text="Chọn tất cả", command=lambda: lb.select_set(0, tk.END)).pack(
        side=tk.LEFT, padx=(0, 6)
    )
    ttk.Button(btn_bar, text="Bỏ chọn", command=lambda: lb.selection_clear(0, tk.END)).pack(
        side=tk.LEFT, padx=(0, 6)
    )

    action_var = tk.StringVar(value="trash")
    ttk.Radiobutton(btn_bar, text="Thùng rác", variable=action_var, value="trash").pack(
        side=tk.LEFT, padx=(12, 4)
    )
    ttk.Radiobutton(btn_bar, text="Xóa vĩnh viễn", variable=action_var, value="delete").pack(
        side=tk.LEFT
    )

    btn_apply = ttk.Button(frm, text="Xóa các thư đã chọn")
    btn_apply.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

    status = ttk.Label(frm, text="Chưa tải.")
    status.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def set_status(msg: str) -> None:
        status.config(text=msg)

    def fill_list(rows: list[dict[str, Any]]) -> None:
        state["rows"] = rows
        lb.delete(0, tk.END)
        if not rows:
            set_status("Không có thư nào khớp.")
            return
        w = len(str(len(rows)))
        for i, r in enumerate(rows, start=1):
            subj = (r.get("subject") or "")[:70]
            sender = (r.get("from") or "")[:50]
            lb.insert(tk.END, f"[{i:{w}}] {subj}  —  {sender}")
        set_status(f"Đã tải {len(rows)} thư. Chọn thư rồi bấm « Xóa các thư đã chọn ».")

    def on_load() -> None:
        raw = max_var.get().strip()
        try:
            n = int(raw)
            if n < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Lỗi", "Nhập số nguyên dương (số lượng thư tối đa).")
            return
        q = query_var.get().strip()
        if not q:
            messagebox.showerror("Lỗi", "Truy vấn không được để trống.")
            return

        btn_load.config(state="disabled")
        set_status("Đang kết nối…")
        root.update_idletasks()

        try:
            creds = get_credentials()
            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            state["service"] = service
        except SystemExit:
            btn_load.config(state="normal")
            return
        except Exception as e:
            messagebox.showerror("Lỗi", str(e))
            btn_load.config(state="normal")
            set_status("Lỗi kết nối.")
            return

        def worker() -> None:
            try:
                rows = list_matching_messages(service, q, n)

                def done() -> None:
                    fill_list(rows)
                    btn_load.config(state="normal")

                root.after(0, done)
            except HttpError as e:
                err = str(e)

                def err_api() -> None:
                    messagebox.showerror("Lỗi API", err)
                    btn_load.config(state="normal")
                    set_status("Lỗi khi tải.")

                root.after(0, err_api)
            except Exception as e:
                err = str(e)

                def err_gen() -> None:
                    messagebox.showerror("Lỗi", err)
                    btn_load.config(state="normal")
                    set_status("Lỗi.")

                root.after(0, err_gen)

        threading.Thread(target=worker, daemon=True).start()

    def on_delete() -> None:
        service = state.get("service")
        rows = state.get("rows") or []
        if not service or not rows:
            messagebox.showwarning("Chú ý", "Chưa có danh sách. Hãy « Tải danh sách » trước.")
            return
        sel = list(lb.curselection())
        if not sel:
            messagebox.showwarning("Chú ý", "Chọn ít nhất một dòng trong danh sách.")
            return
        permanent = action_var.get() == "delete"
        ids = [rows[i]["id"] for i in sel]
        act_name = "xóa vĩnh viễn" if permanent else "chuyển vào thùng rác"
        if not messagebox.askyesno(
            "Xác nhận",
            f"Sẽ {act_name} {len(ids)} thư đã chọn.\n\nTiếp tục?",
        ):
            return

        btn_apply.config(state="disabled")
        set_status("Đang xử lý…")

        n_done = len(ids)

        def worker() -> None:
            try:
                r = apply_action(service, ids, permanent=permanent)

                def refresh() -> None:
                    try:
                        n = int(max_var.get().strip())
                        q = query_var.get().strip()
                        new_rows = list_matching_messages(service, q, n)
                        fill_list(new_rows)
                    except Exception as ex:
                        messagebox.showerror("Lỗi khi làm mới danh sách", str(ex))
                    btn_apply.config(state="normal")
                    set_status(f"Thành công {r.success}, lỗi {r.failed}.")
                    if r.failed:
                        msg = "\n".join(r.errors[:8])
                        if len(r.errors) > 8:
                            msg += "\n…"
                        root.after(
                            0,
                            lambda: messagebox.showwarning(
                                "Một số thư không xử lý được",
                                f"Thành công: {r.success}\nLỗi: {r.failed}\n\n{msg}",
                            ),
                        )

                root.after(0, refresh)
            except Exception as e:
                err = str(e)

                def err_del() -> None:
                    messagebox.showerror("Lỗi", err)
                    btn_apply.config(state="normal")
                    set_status("Lỗi khi xóa.")

                root.after(0, err_del)

        threading.Thread(target=worker, daemon=True).start()

    btn_load.config(command=on_load)
    btn_apply.config(command=on_delete)

    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Liệt kê và xử lý thư Spam / noreply / promotions (Gmail API)."
    )
    parser.add_argument(
        "-q",
        "--query",
        default=DEFAULT_QUERY,
        help=f"Truy vấn Gmail (mặc định: {DEFAULT_QUERY!r})",
    )
    parser.add_argument(
        "-n",
        "--max",
        type=int,
        default=None,
        metavar="N",
        help="Giới hạn số thư tối đa (mặc định: không giới hạn, có phân trang)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Bỏ qua xác nhận cuối (chỉ dùng khi đã hiểu rõ rủi ro)",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Mở giao diện cửa sổ (tkinter).",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Mở giao diện web trong trình duyệt (Chrome nếu có).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8754,
        metavar="P",
        help="Cổng HTTP cho --web (mặc định: 8754).",
    )
    args = parser.parse_args()

    if args.web:
        try:
            from gmail_web import run_web_server
        except ModuleNotFoundError as e:
            print(
                "Thiếu thư viện cho giao diện web (Flask).\n"
                "Cài đặt:  python3 -m pip install flask\n"
                "Hoặc dùng venv trong thư mục dự án:\n"
                "  source .venv/bin/activate\n"
                "  pip install -r requirements.txt\n"
                "  python gmail_cleaner.py --web",
                file=sys.stderr,
            )
            raise SystemExit(1) from e

        run_web_server(port=args.port)
        return

    if args.gui:
        run_gui()
        return

    run_cli(args)


if __name__ == "__main__":
    main()
