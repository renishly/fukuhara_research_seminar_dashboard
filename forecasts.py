"""Members' weekly forecasts, and the numbers behind the Forecasts table.

An agent sends one forecast per company and week (submit_forecast()), or its
member fills in the form. The newest one in a week counts for that week, and
earlier weeks stay, so the trend comes for free. A monitor marked as the
forecast takes their place with its own history (load()). One row = one member
and one company. The market price comes from prices.py, by stock code; only a company
that isn't on Yahoo Finance uses the price its agent reported, under the title the
agent gave it.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

import prices
from db import AgentForecast, AgentMonitor, AgentName, as_utc, utc_now
from web import JST, templates

WEEK = re.compile(r"^(\d{4})-W(\d{2})$")
MAX_WEEKS = 8  # shown at most; the table starts with 4
VIEWS = {"overweight": ("Overweight", "o"), "buy": ("Buy", "o"), "neutral": ("Neutral", "n"), "hold": ("Hold", "n"),
         "underweight": ("Underweight", "u"), "sell": ("Sell", "u")}
SAME_CURRENCY = {"YEN": "JPY", "円": "JPY", "¥": "JPY", "￥": "JPY", "$": "USD", "US$": "USD", "€": "EUR", "£": "GBP"}
AMOUNT = re.compile(r"^\s*(US\$|[¥￥$€£])?\s*([+-]?[\d,]*\.?\d+)\s*(%|円|[Yy]en\b|[A-Z]{3}\b)?(?=[\s(]|$)")


# ---------------------------------------------------------------------------
# Weeks and reading what was sent
# ---------------------------------------------------------------------------


def week_of(moment: datetime) -> str:
    year, week, _ = as_utc(moment).astimezone(JST).isocalendar()
    return f"{year}-W{week:02d}"


def monday_of(week: str) -> date | None:
    match = WEEK.match(week or "")
    try:
        return date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1) if match else None
    except ValueError:
        return None


def week_before(week: str, count: int = 1) -> str:
    year, number, _ = (monday_of(week) - timedelta(weeks=count)).isocalendar()
    return f"{year}-W{number:02d}"


def last_weeks(count: int, now: datetime | None = None) -> list[str]:
    """The last `count` weeks, oldest first, ending with this one (Japan time)."""
    this = week_of(now or utc_now())
    return [week_before(this, back) for back in range(count - 1, -1, -1)]


CURRENCY_SIGNS = re.compile(r"[,¥￥$€£円]")


def read_number(raw) -> float | None:
    """ "1,240", "¥1,240", 1240 -> 1240.0; None if it isn't a number."""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        number = float(CURRENCY_SIGNS.sub("", str(raw)).strip())
    except ValueError:
        return None
    return number if number == number and abs(number) < 1e15 else None


def read_value(raw) -> tuple[float | None, str | None]:
    """A forecast's value: (number, None), or (None, a decision in words)."""
    if isinstance(raw, bool):
        return None, "Yes" if raw else "No"
    if (number := read_number(raw)) is not None:
        return number, None
    text = " ".join(str(raw).split())[:80] if isinstance(raw, (str, int, float)) else ""
    return None, text or None


def read_amount(raw) -> tuple[float, str] | None:
    """A monitor's value as (number, unit): "1,240 JPY" -> (1240.0, "JPY"). None if it doesn't start with a number."""
    found = AMOUNT.match(str(raw or ""))
    value = read_number(found.group(2)) if found else None
    return None if value is None else (value, currency(found.group(1) or found.group(3) or ""))


def number(value: float | str | None) -> str:
    """1205.0 -> "1,205"; 12.345 -> "12.35"; words as they are."""
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    return f"{value:,.0f}" if abs(value) >= 100 or value == int(value) else f"{value:,.2f}"


def view_key(view: str) -> str:
    return VIEWS.get((view or "").lower(), ("", "n"))[1]


def currency(unit: str) -> str:
    unit = (unit or "").strip().upper()
    return SAME_CURRENCY.get(unit, unit)


templates.env.filters["num"] = number
templates.env.globals["view_key"] = view_key
templates.env.globals["company_key"] = lambda forecast: company_key(forecast)


# ---------------------------------------------------------------------------
# One member's forecasts of one company, week by week
# ---------------------------------------------------------------------------


@dataclass
class Point:
    """One week of a row."""

    week: str
    forecast: AgentForecast | None = None
    market: float | None = None  # the close on the day it was sent (or that week's last close)

    @property
    def label(self) -> str:
        return f"Wk {int(self.week[-2:])}"

    @property
    def value(self) -> float | None:
        return self.forecast.value if self.forecast else None

    @property
    def shown(self) -> str:
        """The forecast in words: a price, or a decision."""
        if self.forecast is None:
            return ""
        return number(self.forecast.value if self.forecast.value is not None else self.forecast.decision)

    @property
    def gap(self) -> float | None:
        """How far the forecast is from the market that week, in %."""
        return (self.value / self.market - 1) * 100 if self.value is not None and self.market else None


@dataclass
class Row:
    owner_id: int
    latest: AgentForecast  # the newest forecast of this company
    points: list[Point]  # oldest week first
    agent: AgentName | None = None
    today: float | None = None  # today's market price...
    today_day: date | None = None  # ...the close of this day
    reported: bool = False  # the price came from the agent, not from prices.py...
    price_name: str = "Market price"  # ...and is then called what the agent calls it
    note: str = ""
    history: list[AgentForecast] = field(default_factory=list)  # newest first, one per week

    @property
    def current(self) -> bool:
        """Is there a forecast for this week?"""
        return self.points[-1].forecast is not None

    @property
    def change(self) -> dict | None:
        """This week's forecast against the one before: {"amount", "percent", "weeks"}."""
        if not self.current:
            return None
        earlier = next((p for p in self.points[-2::-1] if p.value is not None), None)
        now = self.points[-1].value
        if now is None or earlier is None:
            return None
        return {"amount": now - earlier.value, "percent": (now / earlier.value - 1) * 100 if earlier.value else 0.0}

    @property
    def gap(self) -> float | None:
        """This week's forecast against today's market price, in %."""
        value = self.points[-1].value
        return (value / self.today - 1) * 100 if value is not None and self.today else None


@dataclass
class MonitorWeek:
    """One saved week of a monitor marked as the forecast. Used just like an
    AgentForecast, but never stored: it's read from the monitor's history."""

    monitor_id: int
    monitor_name: str
    owner_id: int
    course_id: int
    agent_id: int
    company: str
    stock: str | None
    week: str
    value: float
    unit: str
    created_at: datetime
    decision: str | None = None
    view: str = ""
    reason: str | None = None
    reported_market: float | None = None
    reported_name: str | None = None
    evidence: list | None = None
    data_points: dict | None = None


def load(db: Session, course_ids: int | list[int], owner_id: int | None = None) -> list[tuple]:
    """The forecasts of a class (or several, or of one member) with their
    agents, newest first. Where a member marked a monitor as their forecast, that
    company's forecasts ARE the monitor's saved weeks; those an agent sent stay
    stored, and show again when the monitor is unmarked."""
    course_ids = [course_ids] if isinstance(course_ids, int) else course_ids

    def every(model):
        statement = select(model, AgentName).join(AgentName, AgentName.id == model.agent_id).where(
            model.course_id.in_(course_ids))
        return statement if owner_id is None else statement.where(model.owner_id == owner_id)

    sent = db.exec(every(AgentForecast).order_by(AgentForecast.created_at.desc(), AgentForecast.id.desc())).all()
    place = lambda item: (item.course_id, item.owner_id, company_key(item))  # noqa: E731
    marked = {place(monitor): (monitor, agent) for monitor, agent in db.exec(every(AgentMonitor).where(
        AgentMonitor.is_forecast, AgentMonitor.company.is_not(None))).all() if monitor.history}
    if not marked:
        return list(sent)
    found, replaced = [], {}
    for forecast, agent in sent:
        if place(forecast) in marked:
            replaced.setdefault(place(forecast), {}).setdefault(forecast.week, forecast)
        else:
            found.append((forecast, agent))
    for key, (monitor, agent) in marked.items():
        by_week = replaced.get(key, {})
        usual_unit = next((f.unit for f in by_week.values() if f.unit), "")
        for week, (value, unit, when, *own_price) in monitor.history.items():
            line = MonitorWeek(monitor.id, monitor.name, monitor.owner_id, monitor.course_id, agent.id, monitor.company,
                               monitor.stock, week, value, unit or usual_unit, datetime.fromisoformat(when))
            same_week = by_week.get(week)
            if same_week:  # what the agent said about the company that week still holds
                line.view = same_week.view
                line.reported_market, line.reported_name = same_week.reported_market, same_week.reported_name
                line.evidence, line.data_points = same_week.evidence, same_week.data_points
                line.reason = same_week.reason if same_week.value == value else None
            if own_price:
                line.reported_market, line.reported_name = own_price
            found.append((line, agent))
    return sorted(found, key=lambda pair: as_utc(pair[0].created_at), reverse=True)


def forecast_url(forecast) -> str:
    """The page of one forecast."""
    if isinstance(forecast, MonitorWeek):
        return f"/monitors/{forecast.monitor_id}/forecast"
    return f"/forecasts/{forecast.id}"


templates.env.globals["forecast_url"] = forecast_url


def company_key(forecast) -> str:
    """Forecasts of the same company belong together: by stock code, else by name."""
    return forecast.stock or forecast.company.casefold()


def companies(loaded: list[tuple[AgentForecast, AgentName]]) -> list[AgentForecast]:
    """The newest forecast of each company, given one member's forecasts from load()."""
    found: dict[str, AgentForecast] = {}
    for forecast, _ in loaded:
        found.setdefault(company_key(forecast), forecast)
    return list(found.values())


def rows(db: Session, loaded: list[tuple[AgentForecast, AgentName]], weeks: int = MAX_WEEKS,
         now: datetime | None = None) -> list[Row]:
    """One row per member and company, with its last `weeks` weeks and the
    market price for each. A company without a forecast in that time is left out."""
    names = last_weeks(weeks, now)
    groups: dict[tuple[int, str], dict[str, AgentForecast]] = {}
    agents: dict[int, AgentName] = {}
    for forecast, agent in loaded:  # newest first, so the first one seen of a week counts
        agents[agent.id] = agent
        groups.setdefault((forecast.owner_id, company_key(forecast)), {}).setdefault(forecast.week, forecast)
    groups = {key: by_week for key, by_week in groups.items() if any(week in by_week for week in names)}
    markets = prices.histories(db, {f.stock for by_week in groups.values() for f in by_week.values()})
    today = as_utc(now or utc_now()).astimezone(JST).date()
    result = []
    for (owner_id, _), by_week in groups.items():
        latest = max(by_week.values(), key=lambda f: (f.week, as_utc(f.created_at)))
        row = Row(owner_id, latest, [], agents.get(latest.agent_id),
                  history=sorted(by_week.values(), key=lambda f: f.week, reverse=True))
        market = markets.get(latest.stock)
        listed = market is not None  # then only Yahoo's price counts, whatever an agent reported
        if market and currency(latest.unit) and market.currency and currency(latest.unit) != currency(market.currency):
            row.note, market = f"Market price is in {market.currency}, so it isn't compared", None
        for week in names:
            forecast = by_week.get(week)
            row.points.append(Point(
                week, forecast, market_that_week(market, forecast, week, today) if market
                else forecast.reported_market if forecast and not listed else None))
        if market:
            row.today, row.today_day = market.latest, market.latest_day
        elif not listed:
            sent = next((f for f in row.history if f.reported_market is not None), None)
            if sent:
                row.today, row.today_day = sent.reported_market, as_utc(sent.created_at).astimezone(JST).date()
                row.reported, row.price_name = True, sent.reported_name or "Reported price"
        result.append(row)
    result.sort(key=lambda row: row.latest.company.casefold())
    return result


def market_that_week(market: prices.History, forecast: AgentForecast | None, week: str,
                     today: date) -> float | None:
    """The close on the day the forecast was sent; without one, that week's last close."""
    monday = monday_of(week)
    day = min(today, monday + timedelta(days=6))
    if forecast is not None:
        sent = as_utc(forecast.created_at).astimezone(JST).date()
        if monday <= sent <= day:  # (one sent later for an earlier week uses that week's price)
            day = sent
    return market.on(day)


def price_day(shown: list[Row]) -> str:
    """e.g. "close of 25 Dec", the newest day among these rows' prices ("" without any)."""
    days = [row.today_day for row in shown if row.today_day and not row.reported]
    return f"close of {max(days).day} {max(days):%b}" if days else ""


templates.env.globals["price_day"] = price_day
templates.env.globals["price_source"] = prices.SOURCE
