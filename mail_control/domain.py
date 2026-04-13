"""Quy tắc nghiệp vụ thuần (không phụ thuộc Gmail API)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_QUERY = "in:spam OR from:noreply OR from:promotions"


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
