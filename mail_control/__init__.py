"""Mail Control — Gmail cleaner core."""

from mail_control.domain import (
    DEFAULT_QUERY,
    ApplyActionResult,
    build_search_query,
    parse_selection,
)
from mail_control.gmail_service import apply_action, list_matching_messages
from mail_control.oauth import get_credentials

__all__ = [
    "DEFAULT_QUERY",
    "ApplyActionResult",
    "apply_action",
    "build_search_query",
    "get_credentials",
    "list_matching_messages",
    "parse_selection",
]
