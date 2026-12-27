"""Market prices, from Yahoo Finance.

Agents only send a stock code; the site looks the price up itself, so nobody
has to type or trust a number. Everything about Yahoo is in this file: to use
another source, change fetch().

When: the first time someone opens a page after the market has closed, the
stocks on that page are fetched and their closing prices saved (MarketPrice).
Every later visit reads the saved ones. There is no background job. If Yahoo
doesn't answer, the last saved price is shown with its date, and the site
tries again a few minutes later.

Only the stock code is sent, never anything about the person or the forecast.
"""

import re
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import requests
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, delete, select

from db import MarketPrice, as_utc, utc_now

SOURCE = "Yahoo Finance"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
JST = timezone(timedelta(hours=9))
TOKYO = re.compile(r"^\d{3}[0-9A-Z]$")  # 7203, 130A
SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.^=\-]{0,14}$")
TIMEOUT = (2, 3)  # seconds: to connect, to answer
RETRY_AFTER = 300  # seconds before asking again about a stock that failed
CLOSED_BY = 16  # by 16:00 in Japan, the Tokyo close (15:30) is out
MAX_AT_ONCE = 8

_failed: dict[str, float] = {}  # symbol -> when it last failed (kept in memory: one server)


def clean_stock(raw) -> str | None:
    """A stock code as it's stored ("7203", "AAPL"), or None if it can't be one."""
    code = str(raw or "").strip().upper().removesuffix(".T")
    return code if SYMBOL.match(code) else None


def symbol_of(stock: str | None) -> str | None:
    """Yahoo's name for a stock code: Tokyo's end in ".T"."""
    if not stock:
        return None
    return f"{stock}.T" if TOKYO.match(stock) else stock


def last_close_time(now: datetime | None = None) -> datetime:
    """The latest weekday 16:00 in Japan that has passed: prices saved after it are up to date."""
    moment = (now or utc_now()).astimezone(JST)
    close = moment.replace(hour=CLOSED_BY, minute=0, second=0, microsecond=0)
    if close > moment:
        close -= timedelta(days=1)
    while close.weekday() >= 5:
        close -= timedelta(days=1)
    return close.astimezone(timezone.utc)


def fetch(symbol: str) -> tuple[str, dict[date, float]]:
    """(currency, {day: closing price}) for about the last six months. Raises on any problem."""
    response = requests.get(URL.format(symbol=symbol), params={"range": "6mo", "interval": "1d"}, timeout=TIMEOUT,
                            headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    result = response.json()["chart"]["result"][0]
    offset = timezone(timedelta(seconds=result["meta"].get("gmtoffset") or 0))
    closes = result["indicators"]["quote"][0]["close"]
    days = {datetime.fromtimestamp(stamp, offset).date(): round(float(close), 4)
            for stamp, close in zip(result["timestamp"], closes) if close is not None}
    # While the market is open, the last "close" is only the price so far: leave it out.
    period = (result["meta"].get("currentTradingPeriod") or {}).get("regular") or {}
    if period.get("start", 0) <= time.time() < period.get("end", 0):
        days.pop(datetime.now(offset).date(), None)
    if not days:
        raise ValueError("no prices")
    return str(result["meta"].get("currency") or "")[:8], days


@dataclass
class History:
    """One stock's saved closing prices."""

    symbol: str
    currency: str = ""
    days: list[date] = field(default_factory=list)  # oldest first
    closes: list[float] = field(default_factory=list)

    def on(self, day: date) -> float | None:
        """The close on that day, or the last one before it (weekends, holidays)."""
        index = bisect_right(self.days, day)
        return self.closes[index - 1] if index else None

    @property
    def latest(self) -> float | None:
        return self.closes[-1] if self.closes else None

    @property
    def latest_day(self) -> date | None:
        return self.days[-1] if self.days else None


def _saved(db: Session, symbols: set[str]) -> tuple[dict[str, History], dict[str, datetime]]:
    found = {symbol: History(symbol) for symbol in symbols}
    fetched: dict[str, datetime] = {}
    for row in db.exec(select(MarketPrice).where(MarketPrice.symbol.in_(symbols)).order_by(MarketPrice.day)).all():
        history = found[row.symbol]
        history.days.append(row.day)
        history.closes.append(row.close)
        history.currency = row.currency or history.currency
        fetched[row.symbol] = max(as_utc(row.fetched_at), fetched.get(row.symbol, as_utc(row.fetched_at)))
    return found, fetched


def _try_fetch(symbol: str):
    try:
        return symbol, fetch(symbol)
    except Exception as error:  # noqa: BLE001 - whatever went wrong, the page still opens
        print(f"Market price of {symbol}: {type(error).__name__}")
        return symbol, None


def _save(db: Session, rows: list[MarketPrice]) -> None:
    """Save prices in a session of their own, so the page's own data stays loaded."""
    if not rows:
        return
    with Session(db.get_bind()) as saving:
        try:
            for symbol in {row.symbol for row in rows}:
                days = [row.day for row in rows if row.symbol == symbol]
                saving.exec(delete(MarketPrice).where(MarketPrice.symbol == symbol, MarketPrice.day.in_(days)))
            saving.add_all(rows)
            saving.commit()
        except SQLAlchemyError as error:  # e.g. two visitors at once: the page still opens, and a later one saves them
            saving.rollback()
            print(f"Market prices not saved: {type(error).__name__}")


def listed(db: Session, stock: str | None) -> bool:
    """Does Yahoo have prices for this stock code? (If it doesn't answer: no,
    but its price is used anyway as soon as there is one.)"""
    symbol = symbol_of(stock)
    if symbol is None:
        return False
    if db.exec(select(MarketPrice.day).where(MarketPrice.symbol == symbol).limit(1)).first():
        return True
    if time.monotonic() - _failed.get(symbol, -RETRY_AFTER) < RETRY_AFTER:
        return False
    found = _try_fetch(symbol)[1] is not None
    if not found:
        _failed[symbol] = time.monotonic()
    return found


def histories(db: Session, stocks) -> dict[str, History]:
    """The saved prices of these stock codes, fetching the ones that are out
    of date first: {stock code: History}. Stocks without any price are left out."""
    codes = {stock: symbol_of(stock) for stock in stocks if stock}
    symbols = set(codes.values())
    if not symbols:
        return {}
    found, fetched = _saved(db, symbols)
    due = last_close_time()
    old = [s for s in sorted(symbols) if (s not in fetched or fetched[s] < due)
           and time.monotonic() - _failed.get(s, -RETRY_AFTER) >= RETRY_AFTER]
    if old:
        with ThreadPoolExecutor(MAX_AT_ONCE) as pool:
            replies = list(pool.map(_try_fetch, old))
        now, fresh = utc_now(), []
        for symbol, reply in replies:
            if reply is None:
                _failed[symbol] = time.monotonic()
                continue
            _failed.pop(symbol, None)
            currency, days = reply
            known = dict(zip(found[symbol].days, found[symbol].closes))
            newest = max(days)
            # The newest day is always written: its time says when we last looked.
            fresh += [MarketPrice(symbol=symbol, day=day, close=close, currency=currency, fetched_at=now)
                      for day, close in days.items() if known.get(day) != close or day == newest]
            merged = dict(sorted((known | days).items()))
            found[symbol] = History(symbol, currency, list(merged), list(merged.values()))
        _save(db, fresh)
    return {stock: found[symbol] for stock, symbol in codes.items() if found[symbol].closes}
