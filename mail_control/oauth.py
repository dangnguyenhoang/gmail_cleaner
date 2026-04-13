"""OAuth2 Gmail — đọc/ghi token."""

from __future__ import annotations

import os
import sys

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from mail_control.config import CREDENTIALS_FILE, TOKEN_FILE

# Đọc/sửa thư (liệt kê, thùng rác, xóa vĩnh viễn)
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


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
                    "Tải file OAuth từ Google Cloud Console và đặt đúng đường dẫn "
                    "(hoặc GMAIL_CREDENTIALS_FILE / MAIL_CONTROL_DATA_DIR).",
                    file=sys.stderr,
                )
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return creds
