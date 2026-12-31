from typing import Any, Dict, List

from http_api.responses import send_json
from shelf_sync import ShelfSyncError, list_shelf_sync_books, report_shelf_books


def handle_get_shelf_sync_books(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/shelf-sync/books: return the deduplicated multi-client bookshelf sync pool."""
    send_json(handler, list_shelf_sync_books())


def handle_post_shelf_sync_report(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/shelf-sync/report: record downloaded library book IDs from a KOReader client."""
    try:
        result = report_shelf_books(
            device_id=body.get("device_id"),
            device_name=body.get("device_name"),
            book_ids=body.get("book_ids"),
        )
    except ShelfSyncError as error:
        send_json(handler, {"ok": False, "error": str(error)}, 400)
        return
    send_json(handler, result)
