"""Equity portfolio review routes backed by local positions."""

from fastapi import APIRouter, HTTPException, Query

from backend.db import get_equity_portfolio_review, get_latest_equity_portfolio_review, list_equity_portfolio_reviews
from backend.equity_portfolio import create_and_save_review
from backend.positions import get_positions_view
from backend.notifications.telegram import TelegramConfigError, TelegramSendError, build_portfolio_review_message, get_app_url, portfolio_keyboard, send_html_message_with_optional_buttons

router = APIRouter(prefix="/api/equity-portfolio", tags=["equity-portfolio"])


def _notification_error(exc: Exception) -> HTTPException:
    if isinstance(exc, TelegramConfigError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, TelegramSendError):
        return HTTPException(status_code=502, detail="Telegram send failed")
    return HTTPException(status_code=500, detail="Notification operation failed")


def _positions_for_review() -> list[dict]:
    """Read local positions only; broker sync is exclusively an explicit action."""
    view = get_positions_view()
    positions = view["positions"]
    if not positions:
        raise HTTPException(status_code=400, detail="No positions stored. Sync from DhanHQ v2 / Zerodha Kite or add positions manually first.")
    return positions


@router.post("/reviews")
def create_review():
    return create_and_save_review(_positions_for_review(), enrich=True)


@router.get("/reviews/latest")
def latest_review():
    review = get_latest_equity_portfolio_review()
    return {"review": review, "found": bool(review)}


@router.get("/reviews")
def review_history(limit: int = Query(30, ge=1, le=100)):
    reviews = list_equity_portfolio_reviews(limit=limit)
    return {"reviews": reviews, "count": len(reviews)}


def _send_review(review: dict):
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")
    try:
        result = send_html_message_with_optional_buttons(
            build_portfolio_review_message(review, app_url=get_app_url()), reply_markup=portfolio_keyboard()
        )
        return {"status": "sent", "review_id": review.get("review_id"), "message_id": result.get("result", {}).get("message_id")}
    except Exception as exc:
        raise _notification_error(exc)


@router.post("/reviews/latest/send-telegram")
def send_latest_review_to_telegram():
    review = get_latest_equity_portfolio_review()
    if not review:
        raise HTTPException(status_code=404, detail="No review found")
    return _send_review(review)


@router.get("/reviews/{review_id}")
def review_detail(review_id: str):
    review = get_equity_portfolio_review(review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")
    return review
