"""Fill a LOCAL demo database with sample people and sample work, to try the site.

Never run this against the real (Supabase) database: it refuses unless
DATABASE_URL points at a SQLite file.

Usage (from the app folder, with the same settings as the demo server):
    DATABASE_URL=sqlite:///./demo/v2.db LOCAL_FILES_DIR=./demo/v2-files python scripts/seed_demo.py

It creates, if they don't exist yet (demo-only test values; every password is
demo-password-123): demo-admin, and the students demo-aoi, demo-ken, demo-yui
(Gen 10), demo-sota, demo-mei, demo-riku (Gen 9), in one class with coursework,
agents' outputs, forecasts, monitors and links.

The "Sample ..." companies and their market prices are made up and saved here.
Ken also has a made-up forecast of a real stock (Toyota, 7203), so that one
price does come from Yahoo Finance.
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SEMINAR_TESTING", "1")  # never read a real .env here

if not (os.getenv("DATABASE_URL") or "").startswith("sqlite"):
    sys.exit("Refusing: set DATABASE_URL to a local SQLite file, e.g. sqlite:///./demo/v2.db")

from sqlmodel import Session, select  # noqa: E402

import agentwork  # noqa: E402
import forecasts  # noqa: E402
import prices  # noqa: E402
from db import (AgentName, Course, CourseEnrolledGen, DashboardLink, Gen, MarketPrice, Submission, Task, User,  # noqa: E402
                create_db_and_tables, engine, utc_now)
from names import assign_guest_number  # noqa: E402
from security import hash_password  # noqa: E402
from web import JST  # noqa: E402

PASSWORD = "demo-password-123"
PEOPLE = [("aoi", "Aoi Mori", 10), ("ken", "Ken Ito", 10), ("yui", "Yui Hara", 10), ("sota", "Sota Abe", 9),
          ("mei", "Mei Kato", 9), ("riku", "Riku Ono", 9)]
LINKED = {("aoi", "Earnings reader"), ("ken", "Debate team"), ("yui", "Store counter"), ("mei", "Rate scout")}
N, O, U = "Neutral", "Overweight", "Underweight"
# (person, agent, company, code, forecasts of the last 8 weeks, views, market in those weeks, market today, data points)
FORECASTS = [
    ("aoi", "Earnings reader", "Sample Foods", "SMPL-F", [1120, 1120, 1150, 1165, 1180, 1195, 1210, 1240],
     [N] * 6 + [O, O], [1060, 1072, 1065, 1090, 1118, 1110, 1096, 1102], 1105,
     {"market": ["Nikkei 225", "TOPIX Foods", "USD/JPY", "Share price"],
      "company": ["Q3 results", "Guidance", "Segment sales"], "economic": ["CPI", "Wage growth"],
      "internal": ["Margin model"]}),
    ("ken", "Rent scout", "Sample Realty", "SMPL-R", [1340, 1325, 1325, 1290, 1260, 1240, 1205, 1205],
     [N] * 4 + [U] * 4, [1420, 1405, 1432, 1440, 1428, 1451, 1462, 1475], 1470,
     {"market": 3, "company": 2, "economic": 4, "analyst": 2}),
    ("yui", "Store counter", "Sample Drug", "SMPL-D", [2380, 2350, 2290, 2280, 2310, 2310, 2350, 2420], [N] * 8,
     [2300, 2335, 2310, 2342, 2365, 2350, 2372, 2384], 2390, {"market": 2, "company": 5, "alternative": 3}),
    ("sota", "Rail watcher", "Sample Rail", "SMPL-T", [None] * 5 + [3010, 2980, 2900], [N] * 7 + [U],
     [3205, 3190, 3215, 3180, 3168, 3150, 3160, 3131], 3120,
     {"market": 2, "company": 2, "economic": 1, "news": 2, "internal": 1}),
    ("mei", "Rate scout", "Sample Bank", "SMPL-B", [890, 890, 900, None, 905, 930, 960, None], [N] * 5 + [O] * 3,
     [842, 850, 861, 858, 870, 866, 874, 878], 880, {"market": 3, "economic": 5, "analyst": 1}),
]
REASONS = ["Raised after the Q3 margin beat.", "Lower input costs.", "Small volume revision.", "First forecast."]
# (person, agent, type, title, days ago, data points)
OUTPUTS = [
    ("aoi", "Earnings reader", "weekly", "Q3 margin review: Sample Foods", 1, {"company": 3, "market": 1}),
    ("aoi", "Debate team", "debate", "Can margins hold in 2027?", 3, {"news": 2}),
    ("aoi", "Earnings reader", "weekly", "Volume check, week 50", 8, {"company": 2}),
    ("aoi", "Earnings reader", "report", "Peer margins table", 15, {"company": 1, "market": 2}),
    ("aoi", "Earnings reader", "weekly", "Input costs, week 49", 17, {"internal": 2}),
    ("aoi", "Debate team", "debate", "Is the brand worth a premium?", 18, None),
    ("aoi", "Earnings reader", "report", "Company profile: Sample Foods", 22, None),
    ("ken", "Debate team", "debate", "Bull and bear on Sample Realty", 2, {"news": 5, "analyst": 2}),
    ("ken", "Rent scout", "weekly", "Rent tracker, week 51", 6, {"market": 4}),
    ("ken", "Rent scout", "report", "Office supply outlook", 11, {"economic": 3}),
    ("ken", "Debate team", "debate", "Is the discount deserved?", 16, None),
    ("yui", "Store counter", "weekly", "Store count update, week 51", 4, {"alternative": 6}),
    ("yui", "Store counter", "weekly", "Store count update, week 50", 11, {"company": 2}),
    ("sota", "Industry writer", "report", "Industry note: drugstores", 7, {"company": 4, "news": 3, "analyst": 1}),
    ("mei", "Rate scout", "report", "Rate sensitivity table", 8, {"economic": 5, "market": 2}),
]
# (person, agent, monitor, value, its numbers in the weeks before, the company it's the forecast of)
MONITORS = [
    ("aoi", "Earnings reader", "Input cost index", "102.4", (99.1, 99.8, 100.6, 101.2, 101.9), None),
    ("aoi", "Debate team", "Open questions", "3", (7, 6, 4), None),
    ("aoi", "Earnings reader", "Sample Foods fair value", "1,240 JPY", (1060, 1095, 1080, 1130, 1175, 1160, 1205), "Sample Foods"),
    ("aoi", "Earnings reader", "Sample Foods cautious case", "980 JPY", (1010, 1005, 990, 1000, 970, 985), None),
    ("aoi", "Debate team", "Bull points", "9", (6, 8), None),
    ("aoi", "Debate team", "Bear points", "7", (5, 6), None),
    ("aoi", "Earnings reader", "Gross margin used", "31.4%", (30.9, 31.2), None),
    ("aoi", "Earnings reader", "Sales growth used", "4.2%", (3.8, 4.0), None),
    ("aoi", "Earnings reader", "Next earnings date", "Early February", (), None),
    ("aoi", "Debate team", "Biggest risk", "Wheat prices rising faster than Sample Foods can pass on.", (), None),
    ("aoi", "Earnings reader", "Discount rate", "7.1%", (7.4, 7.2), None),
    ("ken", "Rent scout", "Vacancy rate, central Tokyo", "2.6%", (3.1, 3.0, 2.9, 2.7), None),
    ("ken", "Rent scout", "Discount to market", "-18%", (-9, -12, -15, -17), None),
    ("ken", "Rent scout", "Sample Realty forecast", "1,205 JPY", (1340, 1325, 1300, 1290, 1255, 1240, 1220), "Sample Realty"),
    ("yui", "Store counter", "Store count", "2,184", (2160, 2171, 2178), None),
    ("mei", "Rate scout", "Policy rate used", "0.75%", (0.5, 0.5, 0.75), None),
]
# (title, due in days, who handed it in on time, who handed it in late)
TASKS = [("Valuation memo", -20, "aoi ken yui sota mei", "riku"), ("Peer comparison", -6, "aoi yui mei riku", "ken"),
         ("Model update", 3, "", ""), ("Final report", 17, "", "")]


def unlisted_forecast(db: Session, maker: AgentName, weeks: list[str], sent_at) -> None:
    """Something that isn't on Yahoo Finance: the agent reports its price, with a title."""
    for index, (value, now) in enumerate(((21000, 20100), (21200, 20250), (21200, 20300), (21500, 20450), (21400, 20600),
                                          (21700, 20650), (21900, 20700), (22100, 20800))):
        item = agentwork.add_forecast(db, maker, "Tokyo office rent (sample)", value, unit="JPY", week=weeks[index],
                                      reported_price=now, price_name="Average asking rent per tsubo",
                                      data_points={"alternative": 2, "economic": 1})
        item.created_at = sent_at(index)


def user(db: Session, login_id: str, name: str, role: str, gen_number: int | None) -> User:
    existing = db.exec(select(User).where(User.login_id == login_id)).first()
    if existing:
        return existing
    gen = db.exec(select(Gen).where(Gen.number == gen_number)).first() if gen_number else None
    person = User(login_id=login_id, full_name=name, role=role, gen_id=gen.id if gen else None,
                  password_hash=hash_password(PASSWORD))
    if gen:
        assign_guest_number(db, person)
    db.add(person)
    db.commit()
    db.refresh(person)
    return person


def add_class(db: Session, admin: User, people: dict[str, User], now: datetime) -> None:
    this_month = now.astimezone(JST).date().replace(day=1)
    course = Course(title="Equity Research III", description="Company valuation, term 2. (Sample class)",
                    start_month=this_month, end_month=this_month.replace(year=this_month.year + 1), created_by=admin.id)
    db.add(course)
    db.flush()
    for number in (9, 10):
        gen = db.exec(select(Gen).where(Gen.number == number)).one()
        db.add(CourseEnrolledGen(course_id=course.id, gen_id=gen.id))
    for title, days, on_time, late in TASKS:
        due = (now + timedelta(days=days)).astimezone(JST).replace(hour=17, minute=0, second=0, microsecond=0)
        due = due.astimezone(timezone.utc)
        task = Task(course_id=course.id, kind="assignment", title=title, content_text="Sample instructions.", due_at=due,
                    created_by=admin.id)
        db.add(task)
        db.flush()
        for key in (on_time + " " + late).split():
            db.add(Submission(course_id=course.id, kind="assignment", student_id=people[key].id, title=f"{title} (sample)",
                              task_id=task.id, content_text="Sample text.",
                              created_at=due + timedelta(hours=9 if key in late.split() else -20)))

    def agent(key: str, name: str) -> AgentName:
        found = agentwork.named_agent(db, people[key].id, course.id, name)
        if (key, name) in LINKED:
            found.redang_url = agentwork.REDANG
        return found

    weeks = forecasts.last_weeks(8, now)

    def sent_at(index: int) -> datetime:
        day = forecasts.monday_of(weeks[index]) + timedelta(days=4)  # Fridays, but never in the future
        return min(datetime(day.year, day.month, day.day, 1, tzinfo=timezone.utc), now)

    for number, (key, name, kind, title, days, points) in enumerate(OUTPUTS):
        output = agentwork.add_output(db, agent(key, name), kind, title, "Sample text of what the agent produced.", [], points)
        output.created_at = now - timedelta(days=days, minutes=37 * number)
    for key, name, company, code, values, views, market, today, points in FORECASTS:
        for index, value in enumerate(values):
            if value is not None:
                item = agentwork.add_forecast(
                    db, agent(key, name), company, value, stock=code, unit="JPY", view=views[index], week=weeks[index],
                    reason=REASONS[min(7 - index, 3)], data_points=points,
                    evidence=[{"title": "Sample source", "url": "https://example.com/"}])
                item.created_at = sent_at(index)
        # Made-up prices, marked as fetched far in the future so Yahoo is never asked about them.
        saved = {sent_at(index).date(): float(price) for index, price in enumerate(market)}
        saved[prices.last_close_time(now).astimezone(JST).date()] = float(today)
        db.add_all(MarketPrice(symbol=code, day=day, close=close, currency="JPY",
                               fetched_at=datetime(2099, 1, 1, tzinfo=timezone.utc)) for day, close in saved.items())
    db.commit()  # prices are saved separately, so finish this first
    real = prices.histories(db, {"7203"}).get("7203")
    if real:
        for index, factor in ((5, 1.03), (6, 1.05), (7, 1.09)):
            close = real.on(sent_at(index).date()) or real.latest
            item = agentwork.add_forecast(db, agent("ken", "Rent scout"), "Toyota (made-up forecast)", round(close * factor, -1),
                                          stock="7203", unit="JPY", view=O, week=weeks[index], data_points={"market": 2})
            item.created_at = sent_at(index)
    unlisted_forecast(db, agent("ken", "Rent scout"), weeks, sent_at)
    for key, name, monitor, value, before, company in MONITORS:
        kept = agentwork.set_monitor(db, agent(key, name), monitor, value, forecast=bool(company), company=company)
        if not before:  # words, not a number: no history
            continue
        unit, first = forecasts.read_amount(value)[1], len(weeks) - 1 - len(before)
        kept.history = {weeks[first + n]: [float(number), unit, sent_at(first + n).isoformat()]
                        for n, number in enumerate(before)} | kept.history
    for key, kind, label, url, access in [
            ("aoi", "repo", "Valuation model code", "https://example.com/valuation", "public"),
            ("aoi", "site", "Store count charts", "https://example.com/stores", "keio"),
            ("ken", "site", "Office rent map", "https://example.com/rents", "public")]:
        db.add(DashboardLink(owner_id=people[key].id, course_id=course.id, url=url, kind=kind, label=label, access=access))
    db.commit()


def main() -> None:
    create_db_and_tables()
    with Session(engine) as db:
        admin = user(db, "demo-admin", "Demo Admin", "admin", None)
        people = {key: user(db, f"demo-{key}", name, "student", gen) for key, name, gen in PEOPLE}
        if db.exec(select(Course)).first() is None:
            add_class(db, admin, people, utc_now())
    print("Demo ready.")


if __name__ == "__main__":
    main()
