"""What members' AI agents produced: saving it (from the form and from the
agents themselves), deleting it, and adding it up for the Composition pies.

Everything belongs to one member in one class. The agent is only a name on
it, with an optional link to its page on Redang.
"""

import json
import re
from typing import Any
from urllib.parse import urlsplit

from sqlmodel import Session, delete, func, select, update

import charts
import datapoints
import forecasts
import prices
from db import (AgentForecast, AgentMonitor, AgentName, AgentOutput, Attachment, StoredFile, User, as_utc, utc_now)
from uploads import AGENT_FILE_LIMIT, MAX_FILES_PER_ITEM, UploadRefused, delete_stored_file, save_upload, save_uploads
from web import clean_line, templates

REDANG = "https://redang-tokyo.vercel.app/"
KINDS = {"report": ("Report", "report", "reports"), "weekly": ("Weekly result", "weekly result", "weekly results"),
         "debate": ("Debate", "debate", "debates")}
MAX_AGENT_NAME = 50
MAX_TITLE = 200
MAX_TEXT = 50_000
MAX_MONITOR_NAME = 50
MAX_MONITOR_VALUE = 2000
MAX_EVIDENCE = 20
MAX_OUTPUTS = 10_000  # per member and class
MAX_MONITORS = 100
MAX_PRICE_NAME = 60
MONITOR_WEEKS = 26  # how many weeks of its numbers a monitor keeps
LINK = re.compile(r"^https?://\S+$")

templates.env.globals["REDANG"] = REDANG
templates.env.globals["DATA_LABELS"] = datapoints.LABELS
templates.env.globals["OUTPUT_KINDS"] = {key: names[0] for key, names in KINDS.items()}


class Refused(ValueError):
    """Something sent that can't be saved; the message says why."""


# ---------------------------------------------------------------------------
# Tidying what was sent
# ---------------------------------------------------------------------------


def clean_link(raw: str | None) -> str | None:
    """A web address, if it's a safe http(s) one; None otherwise. (So a link
    can never be a "javascript:" trick that runs code when clicked.)"""
    url = (raw or "").strip()
    return url if url and len(url) <= 2000 and LINK.match(url) else None


def clean_redang(raw: str | None) -> str | None:
    """An agent's Redang address ("" for none). Only pages of Redang itself."""
    url = (raw or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    if clean_link(url) is None or urlsplit(url).hostname != urlsplit(REDANG).hostname:
        raise Refused(f"The Redang link must start with {REDANG}")
    return url


def kind_key(raw: str | None) -> str:
    """ "Weekly result", "weekly", "Agent debate" -> "weekly", "debate"; anything else is a report."""
    text = (raw or "").lower()
    return "debate" if "debate" in text else "weekly" if "week" in text else "report"


def clean_evidence(raw) -> list[dict] | None:
    """Sources: [{"title", "url"}] or plain text or addresses."""
    found = []
    for item in (raw if isinstance(raw, (list, tuple)) else [])[:MAX_EVIDENCE]:
        title, url = (item.get("title"), item.get("url")) if isinstance(item, dict) else (item, item)
        url = clean_link(str(url or ""))
        title = clean_line(str(title or ""))[:200] or url
        if title:
            found.append({"title": title, "url": url})
    return found or None


def as_text(content: Any) -> str:
    """Whatever an agent sent as its content, as text to store."""
    if isinstance(content, str):
        text = content.strip()
    else:
        text = json.dumps(content, ensure_ascii=False, indent=2)
    if len(text) > MAX_TEXT:
        raise Refused(f"The text can be at most {MAX_TEXT:,} characters; send it as a file instead.")
    return text


def needed(raw, what: str, limit: int) -> str:
    text = clean_line(str(raw or ""))
    if not 1 <= len(text) <= limit:
        raise Refused(f"{what} is required (at most {limit} characters).")
    return text


# ---------------------------------------------------------------------------
# Saving. Callers commit.
# ---------------------------------------------------------------------------


def named_agent(db: Session, owner_id: int, course_id: int, name: str) -> AgentName:
    """This member's agent of that name in this class (a new one if there isn't)."""
    name = needed(name, "The agent's name", MAX_AGENT_NAME)
    agent = db.exec(select(AgentName).where(AgentName.owner_id == owner_id, AgentName.course_id == course_id,
                                            func.lower(AgentName.name) == name.lower())).first()
    if agent is None:
        agent = AgentName(owner_id=owner_id, course_id=course_id, name=name)
        db.add(agent)
        db.flush()
    return agent


def add_output(db: Session, agent: AgentName, kind: str, title: str, text: str | None, files: list,
               data_points=None) -> AgentOutput:
    title = needed(title, "A title", MAX_TITLE)
    if not text and not files:
        raise Refused("Add a file, or write what the agent produced.")
    if len(files) > MAX_FILES_PER_ITEM:
        raise Refused(f"There can be at most {MAX_FILES_PER_ITEM} files.")
    kept = db.exec(select(func.count(AgentOutput.id)).where(AgentOutput.owner_id == agent.owner_id,
                                                            AgentOutput.course_id == agent.course_id)).one()
    if kept >= MAX_OUTPUTS:
        raise Refused(f"You have {MAX_OUTPUTS:,} outputs in this class, the most there can be. Delete some old ones.")
    stored = save_uploads(db, files, AGENT_FILE_LIMIT, agent.owner_id)
    output = AgentOutput(owner_id=agent.owner_id, course_id=agent.course_id, agent_id=agent.id, kind=kind_key(kind),
                         title=title, content_text=text or None, data_points=datapoints.clean(data_points))
    db.add(output)
    db.flush()
    for position, saved in enumerate(stored):
        db.add(Attachment(file_id=saved.id, output_id=output.id, position=position))
    return output


def same_stock(db: Session, owner_id: int, course_id: int, company: str, code: str | None) -> str | None:
    """The stock code of a member's company, so that it stays one graph: a code
    given later also goes on the forecasts sent without one, and one left out is
    taken from those before."""
    same = lambda model: (model.owner_id == owner_id, model.course_id == course_id,  # noqa: E731
                          func.lower(model.company) == company.lower())
    if code is None:
        found = (db.exec(select(model.stock).where(*same(model), model.stock.is_not(None))
                         .order_by(model.created_at.desc())).first() for model in (AgentForecast, AgentMonitor))
        return next(filter(None, found), None)
    for model in (AgentForecast, AgentMonitor):
        db.exec(update(model).where(*same(model), model.stock.is_(None)).values(stock=code))
    return code


def own_price(db: Session, price, name, code: str | None) -> tuple[float | None, str | None]:
    """The price an agent reports itself, with its title: only for what isn't on Yahoo Finance."""
    if price in (None, "") and not name:
        return None, None
    value = forecasts.read_number(price)
    if value is None:
        raise Refused("reported_price must be a number: the price now of what you forecast.")
    name = needed(name, "A title saying what the reported price is (price_name)", MAX_PRICE_NAME)
    if prices.listed(db, code):
        raise Refused(f"{code} has a market price on Yahoo Finance, and the dashboard shows that one. Leave out "
                      "reported_price and price_name: they're only for what isn't on Yahoo Finance.")
    return value, name


def add_forecast(db: Session, agent: AgentName, company, value, stock=None, unit="", view="", reason=None, week=None,
                 reported_price=None, price_name=None, evidence=None, data_points=None) -> AgentForecast:
    company = needed(company, "The company", 120)
    price, decision = forecasts.read_value(value)
    if price is None and decision is None:
        raise Refused("The forecast is required: a price, or a decision in words.")
    code = prices.clean_stock(stock)
    if stock and code is None:
        raise Refused("The stock code can't be read. For Tokyo, use the 4 characters, e.g. 7203.")
    week = str(week or "").strip() or forecasts.week_of(utc_now())
    if forecasts.monday_of(week) is None:
        raise Refused("The week must look like 2026-W52.")
    code = same_stock(db, agent.owner_id, agent.course_id, company, code)
    price_now, price_title = own_price(db, reported_price, price_name, code)
    known = forecasts.VIEWS.get(clean_line(str(view or "")).lower())
    forecast = AgentForecast(
        owner_id=agent.owner_id, course_id=agent.course_id, agent_id=agent.id, company=company, stock=code, week=week,
        value=price, decision=decision, unit=clean_line(str(unit or ""))[:12],
        view=known[0] if known else clean_line(str(view or ""))[:20], reason=as_text(str(reason or ""))[:3000] or None,
        reported_market=price_now, reported_name=price_title, evidence=clean_evidence(evidence),
        data_points=datapoints.clean(data_points))
    db.add(forecast)
    return forecast


def set_monitor(db: Session, agent: AgentName, name, value=None, file=None, forecast: bool | None = None,
                company=None, stock=None, reported_price=None, price_name=None) -> AgentMonitor:
    """Create or replace the member's monitor of that name. `forecast` marks it
    as their forecast (True, of `company`) or unmarks it (False); None leaves it as it is."""
    name = needed(name, "The monitor's name", MAX_MONITOR_NAME)
    text = ""
    if file is None:
        text = as_text(value) if value is not None else ""
        if not text or len(text) > MAX_MONITOR_VALUE:
            raise Refused(f"The monitor's value is required (at most {MAX_MONITOR_VALUE:,} characters).")
    monitor = db.exec(select(AgentMonitor).where(
        AgentMonitor.owner_id == agent.owner_id, AgentMonitor.course_id == agent.course_id,
        func.lower(AgentMonitor.name) == name.lower())).first()
    if monitor is None:
        kept = db.exec(select(func.count(AgentMonitor.id)).where(AgentMonitor.owner_id == agent.owner_id,
                                                                 AgentMonitor.course_id == agent.course_id)).one()
        if kept >= MAX_MONITORS:
            raise Refused(f"There can be at most {MAX_MONITORS} monitors. Delete one you no longer need.")
        monitor = AgentMonitor(owner_id=agent.owner_id, course_id=agent.course_id, agent_id=agent.id, name=name, value="")
    old_file = monitor.file_id
    stored = save_upload(db, file, AGENT_FILE_LIMIT, agent.owner_id) if file is not None else None
    monitor.agent_id, monitor.updated_at = agent.id, utc_now()
    monitor.value, monitor.file_id = (stored.filename, stored.id) if stored else (text, None)
    remember(monitor)
    db.add(monitor)
    db.flush()
    delete_stored_file(db, old_file)
    if forecast and not (monitor.is_forecast and not company and not stock):
        mark_forecast(db, monitor, company, stock)
    elif forecast is False:
        monitor.is_forecast = False
    price, title = own_price(db, reported_price, price_name, monitor.stock if monitor.is_forecast else prices.clean_stock(stock))
    if title:
        if monitor.file_id is not None or forecasts.read_amount(monitor.value) is None:
            raise Refused("reported_price needs a monitor whose value starts with a number, like 1,240 JPY.")
        week = forecasts.week_of(monitor.updated_at)
        monitor.history = monitor.history | {week: [*monitor.history[week][:3], price, title]}
    return monitor


# ---------------------------------------------------------------------------
# The one monitor that is the member's forecast. Callers commit.
# ---------------------------------------------------------------------------


def remember(monitor: AgentMonitor) -> None:
    """Keep the monitor's number as its value of the week it was set in, whether
    it's marked or not: so marking it later has a history to show."""
    amount = forecasts.read_amount(monitor.value) if monitor.file_id is None else None
    if amount is not None:
        when = as_utc(monitor.updated_at)
        history, week = dict(monitor.history or {}), forecasts.week_of(when)
        history[week] = [*amount, when.isoformat(), *history.get(week, [])[3:]]  # a price reported this week stays
        monitor.history = {week: history[week] for week in sorted(history)[-MONITOR_WEEKS:]}


def mark_forecast(db: Session, monitor: AgentMonitor, company=None, stock=None) -> None:
    """Make this the member's forecast in this class, in place of the one marked
    before: that company's graph is then this monitor's history (forecasts.load())."""
    if monitor.file_id is not None or forecasts.read_amount(monitor.value) is None:
        raise Refused("Only a monitor whose value starts with a number, like 1,240 JPY, can be your forecast.")
    monitor.company, monitor.stock = forecast_company(db, monitor, company, stock)
    db.exec(update(AgentMonitor).where(AgentMonitor.owner_id == monitor.owner_id, AgentMonitor.id != monitor.id,
                                       AgentMonitor.course_id == monitor.course_id).values(is_forecast=False))
    monitor.is_forecast = True
    remember(monitor)  # (monitors from before v2 have no history yet)
    db.add(monitor)


def forecast_company(db: Session, monitor: AgentMonitor, company, stock) -> tuple[str, str | None]:
    """The (company, stock code) a monitor is a forecast of: as given, as it was
    before, or the only company the member forecasts."""
    code = prices.clean_stock(stock)
    if stock and code is None:
        raise Refused("The stock code can't be read. For Tokyo, use the 4 characters, e.g. 7203.")
    name = clean_line(str(company or ""))[:120]
    known = forecasts.companies(forecasts.load(db, monitor.course_id, monitor.owner_id))
    if not name and not code:
        if monitor.company:
            return monitor.company, monitor.stock
        if len(known) != 1:
            raise Refused("Say which company this is the forecast of (company=, and stock= for its market price).")
        return known[0].company, known[0].stock
    for other in known:
        if (code and other.stock == code) or (not code and other.company.casefold() == name.casefold()):
            return other.company, other.stock
    name = needed(name, "The company", 120)
    return name, same_stock(db, monitor.owner_id, monitor.course_id, name, code)


# ---------------------------------------------------------------------------
# Deleting and joining. Callers commit.
# ---------------------------------------------------------------------------


def delete_output(db: Session, output: AgentOutput) -> None:
    for attachment in db.exec(select(Attachment).where(Attachment.output_id == output.id)).all():
        file_id = attachment.file_id
        db.delete(attachment)
        db.flush()
        delete_stored_file(db, file_id)
    db.delete(output)
    db.flush()


def arrange_monitors(db: Session, owner_id: int, course_id: int, shown: list[int], hidden: list[int]) -> None:
    """Save a member's order of their monitors, and which ones they hid. Ids that
    aren't theirs are ignored; monitors not named (added meanwhile) stay as they are."""
    places = {number: (index, False) for index, number in enumerate(shown)}
    places |= {number: (len(shown) + index, True) for index, number in enumerate(hidden)}
    for monitor in db.exec(select(AgentMonitor).where(AgentMonitor.owner_id == owner_id,
                                                      AgentMonitor.course_id == course_id)).all():
        if monitor.id in places:
            monitor.position, monitor.hidden = places[monitor.id]
            db.add(monitor)


def delete_monitor(db: Session, monitor: AgentMonitor) -> None:
    file_id = monitor.file_id
    db.delete(monitor)
    db.flush()
    delete_stored_file(db, file_id)


def delete_all(db: Session, owner_id: int | None = None, course_id: int | None = None) -> None:
    """Everything agents made for one member, or in one class."""
    mine = lambda model: (model.owner_id == owner_id) if owner_id is not None else (model.course_id == course_id)  # noqa: E731
    for output in db.exec(select(AgentOutput).where(mine(AgentOutput))).all():
        delete_output(db, output)
    for monitor in db.exec(select(AgentMonitor).where(mine(AgentMonitor))).all():
        delete_monitor(db, monitor)
    db.exec(delete(AgentForecast).where(mine(AgentForecast)))
    db.exec(delete(AgentName).where(mine(AgentName)))


def join_agents(db: Session, gone: AgentName, kept: AgentName) -> None:
    """Two names for the same agent: give everything of `gone` to `kept`."""
    for model in (AgentOutput, AgentForecast, AgentMonitor):
        db.exec(update(model).where(model.agent_id == gone.id).values(agent_id=kept.id))
    kept.redang_url = kept.redang_url or gone.redang_url
    kept.old_key_hash = kept.old_key_hash or gone.old_key_hash
    db.add(kept)
    db.delete(gone)


# ---------------------------------------------------------------------------
# Reading one member's work
# ---------------------------------------------------------------------------

FILE_WORDS = {"pdf": "PDF", "csv": "CSV", "html": "HTML", "htm": "HTML", "md": "Text", "txt": "Text", "json": "JSON",
              "xlsx": "Excel", "docx": "Word", "pptx": "PowerPoint", "png": "Image", "jpg": "Image", "jpeg": "Image"}


def format_of(filenames: list[str]) -> str:
    """ "PDF", "Text", "3 files"... for an output's line in the list."""
    if not filenames:
        return "Text"
    if len(filenames) > 1:
        return f"{len(filenames)} files"
    extension = filenames[0].rsplit(".", 1)[-1].lower() if "." in filenames[0] else ""
    return FILE_WORDS.get(extension, extension.upper()[:5] or "File")


def output_lines(db: Session, *where, limit: int | None = None, people: bool = False) -> list[dict]:
    """Outputs for a list, newest first, without their text:
    {"id", "kind", "title", "created_at", "agent", "format", "person", ...}."""
    columns = [AgentOutput.id, AgentOutput.kind, AgentOutput.title, AgentOutput.created_at, AgentOutput.owner_id,
               AgentOutput.course_id, AgentOutput.data_points, AgentName]
    statement = select(*columns, *([User] if people else [])).join(AgentName, AgentName.id == AgentOutput.agent_id)
    if people:
        statement = statement.join(User, User.id == AgentOutput.owner_id)
    statement = statement.where(*where).order_by(AgentOutput.created_at.desc(), AgentOutput.id.desc())
    found = db.exec(statement.limit(limit) if limit else statement).all()
    names: dict[int, list[str]] = {}
    if found:
        wanted = select(AgentOutput.id).where(*where) if limit is None else [row[0] for row in found]
        for output_id, filename in db.exec(select(Attachment.output_id, StoredFile.filename)
                                           .join(StoredFile, StoredFile.id == Attachment.file_id)
                                           .where(Attachment.output_id.in_(wanted)).order_by(Attachment.position)).all():
            names.setdefault(output_id, []).append(filename)
    return [{"id": row[0], "kind": row[1], "title": row[2], "created_at": as_utc(row[3]), "owner_id": row[4],
             "course_id": row[5], "data_points": row[6], "agent": row[7], "person": row[8] if people else None,
             "format": format_of(names.get(row[0], []))} for row in found]


def kinds_in_words(outputs: list[dict]) -> str:
    """ "2 reports, 1 debate"."""
    words = []
    for key, (_, one, many) in KINDS.items():
        if count := sum(output["kind"] == key for output in outputs):
            words.append(f"{count} {one if count == 1 else many}")
    return ", ".join(words)


def agent_parts(outputs: list[dict]) -> list[dict]:
    """The "Which agent submitted what" pie: one part per agent, the first one
    seen in this class first, so an agent keeps its colour."""
    by_agent: dict[int, list[dict]] = {}
    for output in outputs:
        by_agent.setdefault(output["agent"].id, []).append(output)
    found = []
    for index, agent_id in enumerate(sorted(by_agent)):
        mine = by_agent[agent_id]
        colour = charts.AGENT_COLOURS[index] if index < len(charts.AGENT_COLOURS) else charts.REST_COLOUR
        found.append({"label": mine[0]["agent"].name, "agent": mine[0]["agent"], "count": len(mine), "colour": colour,
                      "kinds": kinds_in_words(mine), "url": mine[0]["agent"].redang_url})
    return found


def composition(outputs: list[dict], sent: list[AgentForecast]) -> dict:
    """The two Composition pies of one member."""
    totals = datapoints.total_up([output["data_points"] for output in outputs] + [f.data_points for f in sent])
    return {"agents": agent_parts(outputs), "data": datapoints.parts(totals)}


templates.env.globals["data_parts"] = lambda entry: datapoints.parts(datapoints.total_up([entry]))
