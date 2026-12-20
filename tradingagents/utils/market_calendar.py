"""Indian market calendar utilities — NSE/BSE trading hours, holidays, sessions."""

from datetime import date, datetime, time, timedelta
from typing import Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
PRE_MARKET_OPEN = time(9, 0)
POST_MARKET_CLOSE = time(16, 0)

# NSE holidays for 2025-2028 (update annually from official NSE circulars)
# Source: NSE circulars + statutory Indian public/Maharashtra holidays
NSE_HOLIDAYS = {
    # 2025
    date(2025, 2, 26),  # Mahashivratri
    date(2025, 3, 14),  # Holi
    date(2025, 3, 31),  # Id-Ul-Fitr (Ramadan)
    date(2025, 4, 10),  # Shri Mahavir Jayanti
    date(2025, 4, 14),  # Dr. Ambedkar Jayanti
    date(2025, 4, 18),  # Good Friday
    date(2025, 5, 1),   # Maharashtra Day
    date(2025, 8, 15),  # Independence Day
    date(2025, 8, 27),  # Ganesh Chaturthi
    date(2025, 10, 1),  # Mahatma Gandhi Jayanti / Dussehra
    date(2025, 10, 2),  # Dussehra
    date(2025, 10, 21), # Diwali Laxmi Pujan
    date(2025, 10, 22), # Diwali Balipratipada
    date(2025, 11, 5),  # Guru Nanak Jayanti
    date(2025, 12, 25), # Christmas
    # 2026 (Official NSE Equity Holidays)
    date(2026, 1, 15),  # Municipal Corporation Election - Maharashtra
    date(2026, 1, 26),  # Republic Day
    date(2026, 3, 3),   # Holi
    date(2026, 3, 26),  # Shri Ram Navami
    date(2026, 3, 31),  # Shri Mahavir Jayanti
    date(2026, 4, 3),   # Good Friday
    date(2026, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
    date(2026, 5, 1),   # Maharashtra Day
    date(2026, 5, 28),  # Bakri Id
    date(2026, 6, 26),  # Muharram
    date(2026, 9, 14),  # Ganesh Chaturthi
    date(2026, 10, 2),  # Mahatma Gandhi Jayanti
    date(2026, 10, 20), # Dussehra
    date(2026, 11, 10), # Diwali-Balipratipada
    date(2026, 11, 24), # Prakash Gurpurb Sri Guru Nanak Dev
    date(2026, 12, 25), # Christmas
    # 2027 (Verified fixed & statutory weekday holidays; weekend holidays omitted)
    date(2027, 1, 26),  # Republic Day (Tuesday)
    # TODO: Verify Holi 2027 date (2027-03-22 vs 2027-03-23) against official NSE 2027 circular once published
    date(2027, 3, 26),  # Good Friday (Friday)
    date(2027, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti (Wednesday)
    date(2027, 4, 15),  # Shri Ram Navami (Thursday)
    date(2027, 4, 19),  # Shri Mahavir Jayanti (Monday)
    # TODO: Verify lunar/regional 2027 dates (Id-Ul-Fitr, Bakri Id, Muharram, Buddha Pournima, Guru Nanak Jayanti) via official NSE 2027 circular
    date(2027, 10, 29), # Diwali Laxmi Pujan (Friday; Muhurat Trading expected)
    date(2027, 11, 1),  # Diwali-Balipratipada (Monday)
    # 2028 (Verified fixed statutory weekday holidays; NSE 2028 circular issued late 2027)
    date(2028, 1, 26),  # Republic Day (Wednesday)
    # TODO: Verify movable 2028 NSE holidays (Mahashivratri, Holi, Ram Navami, Mahavir Jayanti, Buddha Pournima, Eid, Muharram, Ganesh Chaturthi, Dussehra, Diwali, Guru Nanak Jayanti) via official NSE 2028 circular
    date(2028, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti & Good Friday (Friday)
    date(2028, 5, 1),   # Maharashtra Day (Monday)
    date(2028, 8, 15),  # Independence Day (Tuesday)
    date(2028, 10, 2),  # Mahatma Gandhi Jayanti (Monday)
    date(2028, 12, 25), # Christmas (Monday)
}


def is_market_open(dt: Optional[datetime] = None) -> bool:
    """Check if the Indian stock market is currently open."""
    if dt is None:
        dt = datetime.now(IST)
    elif dt.tzinfo is None:
        dt = IST.localize(dt)

    if not is_trading_day(dt.date()):
        return False

    current_time = dt.time()
    return MARKET_OPEN <= current_time <= MARKET_CLOSE


def is_trading_day(d: Optional[date] = None) -> bool:
    """Check if a given date is a trading day (weekday + not a holiday)."""
    if d is None:
        d = datetime.now(IST).date()
    # Weekends
    if d.weekday() >= 5:
        return False
    # NSE holidays
    if d in NSE_HOLIDAYS:
        return False
    return True


def next_trading_day(d: Optional[date] = None) -> date:
    """Get the next trading day after the given date."""
    if d is None:
        d = datetime.now(IST).date()
    candidate = d + timedelta(days=1)
    while not is_trading_day(candidate):
        candidate += timedelta(days=1)
    return candidate


def previous_trading_day(d: Optional[date] = None) -> date:
    """Get the previous trading day before the given date."""
    if d is None:
        d = datetime.now(IST).date()
    candidate = d - timedelta(days=1)
    while not is_trading_day(candidate):
        candidate -= timedelta(days=1)
    return candidate


def get_market_session(dt: Optional[datetime] = None) -> str:
    """Get the current market session.

    Returns one of: "pre_market", "open", "closing_hour", "post_market", "closed"
    """
    if dt is None:
        dt = datetime.now(IST)
    elif dt.tzinfo is None:
        dt = IST.localize(dt)

    if not is_trading_day(dt.date()):
        return "closed"

    current_time = dt.time()

    if current_time < PRE_MARKET_OPEN:
        return "closed"
    elif current_time < MARKET_OPEN:
        return "pre_market"
    elif current_time <= time(14, 30):
        return "open"
    elif current_time <= MARKET_CLOSE:
        return "closing_hour"
    elif current_time <= POST_MARKET_CLOSE:
        return "post_market"
    else:
        return "closed"
