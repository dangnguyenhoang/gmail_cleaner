"""Đường dẫn cấu hình — có thể ghi đè bằng biến môi trường (Docker / volume)."""

from __future__ import annotations

import os

# Thư mục dữ liệu (credentials + token). Mặc định: thư mục làm việc hiện tại.
_DATA_DIR = os.path.abspath(os.environ.get("MAIL_CONTROL_DATA_DIR", os.getcwd()))

CREDENTIALS_FILE = os.environ.get(
    "GMAIL_CREDENTIALS_FILE",
    os.path.join(_DATA_DIR, "credentials.json"),
)
TOKEN_FILE = os.environ.get(
    "GMAIL_TOKEN_FILE",
    os.path.join(_DATA_DIR, "token.json"),
)
