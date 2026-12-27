"""Forecasts week by week, market prices by stock code, and data points."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

import charts
import datapoints
import forecasts
import prices
from db import AgentForecast, AgentName, MarketPrice, utc_now

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)  # Friday 18:00 in Japan, week 52


@pytest.fixture
def course(create_class):
    return create_class(enrolled_gens=[9])


@pytest.fixture
def taro(make_person):
    return make_person("student", "taro", "Yamada Taro", gen=9)


@pytest.fixture
def forecast(engine, taro, course):
    """forecast(week, value, **more): one saved forecast of Taro's agent."""
    with Session(engine) as db:
        agent = AgentName(owner_id=taro.id, course_id=course, name="Reader")
        db.add(agent)
        db.commit()
        agent_id = agent.id

    def make(week, value, company="Toyota", stock="7203", unit="JPY", **more):
        monday = forecasts.monday_of(week)
        when = datetime(monday.year, monday.month, monday.day, 3, tzinfo=timezone.utc) + timedelta(days=2)
        with Session(engine) as db:
            db.add(AgentForecast(owner_id=taro.id, course_id=course, agent_id=agent_id, company=company, stock=stock,
                                 week=week, value=value, unit=unit, **({"created_at": when} | more)))
            db.commit()

    return make


def rows(engine, course, now=NOW, weeks=8):
    with Session(engine) as db:
        return forecasts.rows(db, forecasts.load(db, course), weeks, now)


# --- Weeks and values -------------------------------------------------------------------


def test_weeks_change_on_monday_in_japan():
    sunday_night = datetime(2026, 12, 27, 14, 59, tzinfo=timezone.utc)
    assert forecasts.week_of(sunday_night) == "2026-W52" and forecasts.week_of(sunday_night + timedelta(minutes=1)) == "2026-W53"
    assert forecasts.week_before("2027-W01") == "2026-W53"
    assert forecasts.monday_of("2026-W99") is None and forecasts.monday_of("last week") is None
    assert forecasts.last_weeks(4, NOW) == ["2026-W49", "2026-W50", "2026-W51", "2026-W52"]


def test_reading_values():
    assert forecasts.read_value("¥1,240") == (1240, None) and forecasts.read_value(3.5) == (3.5, None)
    assert forecasts.read_value("Yes") == (None, "Yes") and forecasts.read_value(" ") == (None, None)
    for bad in (True, float("nan"), float("inf")):
        assert forecasts.read_value(bad)[0] is None


def test_reading_a_monitors_amount():
    read = forecasts.read_amount
    assert read("1,240 JPY") == (1240, "JPY") and read("¥1,240") == (1240, "JPY") and read("1240円") == (1240, "JPY")
    assert read("US$ 12.5 (base case)") == (12.5, "USD") and read("-18%") == (-18, "%") and read("3 open questions") == (3, "")
    assert read(3900) == (3900, "") and [read(bad) for bad in ("fine", "", None, "1.5M", "5:30", "Q3")] == [None] * 6


# --- Rows ------------------------------------------------------------------------------


def test_a_row_compares_with_last_week_and_todays_market(engine, course, forecast, market):
    market["7203.T"] = ("JPY", {date(2026, 12, 16): 1000.0, date(2026, 12, 23): 1050.0, date(2026, 12, 25): 1100.0})
    forecast("2026-W51", 1200)
    forecast("2026-W52", 1210)
    forecast("2026-W52", 1210 + 22, created_at=NOW - timedelta(hours=5))  # sent again: the newest counts
    row = rows(engine, course)[0]
    assert [p.value for p in row.points[-3:]] == [None, 1200, 1232]
    assert row.change["amount"] == 32 and round(row.change["percent"], 1) == 2.7
    assert row.today == 1100 and row.today_day == date(2026, 12, 25) and round(row.gap) == 12
    assert row.points[-2].market == 1000  # the close of the day it was sent


def test_a_row_without_this_weeks_forecast_has_no_change_or_gap(engine, course, forecast, market):
    market["7203.T"] = ("JPY", {date(2026, 12, 25): 1100.0})
    forecast("2026-W50", 1200)
    row = rows(engine, course)[0]
    assert not row.current and row.change is None and row.gap is None and row.today == 1100


def test_old_forecasts_drop_out_of_the_table(engine, course, forecast):
    forecast("2026-W49", 1)
    assert len(rows(engine, course)) == 1
    assert rows(engine, course, NOW + timedelta(weeks=9)) == []


def test_what_isnt_on_yahoo_uses_the_agents_own_price_and_title(engine, taro, course, forecast):
    forecast("2026-W51", 480, company="Office rent", stock=None, reported_market=390, reported_name="Old title")
    forecast("2026-W52", 500, company="Office rent", stock=None, reported_market=400, reported_name="Average <rent>")
    row = rows(engine, course)[0]
    assert row.reported and row.today == 400 and round(row.gap) == 25 and row.price_name == "Average <rent>"
    assert [p.market for p in row.points[-2:]] == [390, 400] and row.today_day == date(2026, 12, 23)
    forecast(forecasts.week_of(utc_now()), 510, company="Office rent", stock=None, reported_market=410,
             reported_name="Average <rent>", created_at=utc_now())
    for url in (f"/classes/{course}?tab=forecasts", f"/classes/{course}/people/{taro.id}", "/forecasts/1"):
        page = taro.get(url).text
        assert "Average &lt;rent&gt;" in page and "<rent>" not in page and "eported by" in page, url
        assert "tab=forecasts" in url or "Market price" not in page  # the title takes its place


def test_yahoos_price_always_wins(engine, course, forecast, market):
    market["7203.T"] = ("USD", {date(2026, 12, 25): 25.0})
    forecast("2026-W52", 500, reported_market=1, reported_name="Mine")
    row = rows(engine, course)[0]  # another currency: not compared, but not the agent's price either
    assert not row.reported and row.today is None and row.points[-1].market is None and row.note


def test_other_currencies_are_not_compared(engine, course, forecast, market):
    market["AAPL"] = ("USD", {date(2026, 12, 24): 200.0})
    forecast("2026-W52", 30000, company="Apple", stock="AAPL", unit="JPY")
    row = rows(engine, course)[0]
    assert row.today is None and row.gap is None and "USD" in row.note


def test_pages_with_forecasts(engine, taro, admin, course, forecast, market):
    week = forecasts.week_of(utc_now())
    market["7203.T"] = ("JPY", {utc_now().date(): 3540.0})
    forecast(week, 3900, created_at=utc_now(), view="Overweight", reason="Strong yen", data_points={"market": ["Nikkei 225"]},
             evidence=[{"title": "Briefing", "url": "https://example.com/b"}])
    forecast(week, None, company="Deal", stock=None, decision="Yes", unit="", created_at=utc_now())
    for url in (f"/classes/{course}?tab=forecasts", f"/classes/{course}/people/{taro.id}", "/forecasts/1", "/forecasts/2"):
        assert taro.get(url).status_code == 200, url
    table = taro.get(f"/classes/{course}?tab=forecasts").text
    assert "3,900" in table and "3,540" in table and "+10%" in table and "Yahoo Finance" in table
    one = taro.get("/forecasts/1").text
    assert "Strong yen" in one and "https://example.com/b" in one and "Nikkei 225" in one
    assert admin.post("/forecasts/1/delete").status_code == 200 and taro.get("/forecasts/1").status_code == 404


# --- Market prices -----------------------------------------------------------------------


def test_stock_codes():
    assert prices.clean_stock(" 7203.t ") == "7203" and prices.symbol_of("7203") == "7203.T"
    assert prices.symbol_of("130A") == "130A.T" and prices.symbol_of("AAPL") == "AAPL"
    for bad in ("", "no such stock", "../../x", "7203?x=1", "a/b"):
        assert prices.clean_stock(bad) is None


def test_prices_are_fetched_once_per_close(engine, monkeypatch, market):
    asked = []
    market["7203.T"] = ("JPY", {date(2026, 12, 24): 3500.0, date(2026, 12, 25): 3540.0})
    answer = prices.fetch
    monkeypatch.setattr(prices, "fetch", lambda symbol: asked.append(symbol) or answer(symbol))
    with Session(engine) as db:
        assert prices.histories(db, ["7203", None, "7203"])["7203"].latest == 3540
    with Session(engine) as db:
        assert prices.histories(db, ["7203"])["7203"].on(date(2026, 12, 24)) == 3500
        assert asked == ["7203.T"]
        for row in db.exec(select(MarketPrice)).all():  # as if it was last asked last week
            row.fetched_at = utc_now() - timedelta(days=7)
            db.add(row)
        db.commit()
        prices.histories(db, ["7203"])
    assert asked == ["7203.T"] * 2


def test_when_the_market_closes():
    close = lambda *when: prices.last_close_time(datetime(*when, tzinfo=prices.JST)).astimezone(prices.JST)  # noqa: E731
    assert close(2026, 12, 25, 15, 59).date() == date(2026, 12, 24)
    assert close(2026, 12, 25, 16, 0).date() == date(2026, 12, 25)
    assert close(2026, 12, 28, 9, 0).date() == date(2026, 12, 25)  # Monday morning: Friday's


def test_if_yahoo_is_down_the_last_price_stays(engine, monkeypatch, market):
    with Session(engine) as db:
        db.add(MarketPrice(symbol="7203.T", day=date(2026, 12, 1), close=3000, currency="JPY",
                           fetched_at=utc_now() - timedelta(days=20)))
        db.commit()
        asked = []

        def fail(symbol):
            asked.append(symbol)
            raise ConnectionError

        monkeypatch.setattr(prices, "fetch", fail)
        for _ in range(3):
            history = prices.histories(db, ["7203", "9999"])
            assert history["7203"].latest == 3000 and history["7203"].latest_day == date(2026, 12, 1)
            assert "9999" not in history
    assert sorted(asked) == ["7203.T", "9999.T"]  # and it isn't asked again straight away


def test_reading_yahoos_answer(monkeypatch):
    monkeypatch.undo()  # the real fetch(), with a pretend reply
    stamp = lambda day: int(datetime(2026, 12, day, 0, 0, tzinfo=timezone.utc).timestamp())  # noqa: E731
    seen = {}

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"chart": {"result": [{"meta": {"currency": "JPY", "gmtoffset": 32400}, "timestamp": [stamp(24), stamp(25)],
                                          "indicators": {"quote": [{"close": [None, 3540.12345]}]}}]}}

    def get(url, **rest):
        seen.update(rest, url=url)
        return Reply()

    monkeypatch.setattr(prices.requests, "get", get)
    assert prices.fetch("7203.T") == ("JPY", {date(2026, 12, 25): 3540.1235})
    assert seen["url"].endswith("/7203.T") and seen["timeout"]


# --- Drawing, and data points ---------------------------------------------------------------


def test_bars_and_pies():
    up, down, far = charts.bar(2.5, 5), charts.bar(-2.5, 5), charts.bar(500, 5)
    assert up != down and far["width"] == charts.bar(5, 5)["width"]  # never longer than the edge
    whole = charts.pie([{"label": "a", "count": 3, "colour": "#000"}])
    assert whole and charts.pie([]) is not None


def test_data_points_are_filed_by_type():
    assert datapoints.clean(["Nikkei 225", "Q3 results", "Company data: Plant visit"]) == {
        "market": ["Nikkei 225"], "company": ["Q3 results", "Plant visit"]}
    assert datapoints.clean({"Company data": 3, "News": 0, "Whatever": ["Nikkei 225"]}) == {"company": 3, "market": ["Nikkei 225"]}
    assert datapoints.clean("x") is None and datapoints.clean({}) is None and datapoints.clean(None) is None
    totals = datapoints.total_up([{"market": ["A", "B"]}, {"market": ["a"], "news": 2}, None, {"news": 5}])
    assert totals["market"] == 2 and totals["news"] == 5
