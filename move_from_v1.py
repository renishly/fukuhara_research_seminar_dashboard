"""Copying the data from before v2 into v2's tables. Runs once, by itself, the
first time v2 starts on an older database (db.create_db_and_tables()).

It only copies. The old tables stay exactly as they were, so the earlier
version of the site can still be put back. scripts/remove_old_tables.py
exports and removes them later, when an admin decides to.

  Agent                     -> AgentName (its own key still works, for old agents)
  Output                    -> AgentOutput, or AgentForecast for "Forecast"
  Monitor                   -> AgentMonitor (two agents' monitors of the same
                               name get the agent's name added)
  Monitor "Data points"     -> the data points of that agent's latest forecast,
                               or of its latest output
  ExternalLink              -> DashboardLink (not the archived ones)

Not copied, because it's about the agents themselves and lives on Redang now:
skills, votes, trees, activity logs, check-ins, run status, commands, inboxes.
"""

import json
import re

from sqlalchemy import MetaData, Table, inspect, select as sql_select, text
from sqlmodel import Session

import datapoints
from db import (AgentForecast, AgentMonitor, AgentName, AgentOutput, Attachment, DashboardLink, SiteNote, SQLModel,
                as_utc)

NOTE = "moved_from_v1"
OLD_TABLES = ["agent", "checkinspan", "statechange", "event", "command", "output", "monitor", "folder", "agentfolder",
              "notifysetting", "monitornotifysetting", "feedfilter", "inboxfile", "skillcategory", "skill", "skilltree",
              "skillvote", "skillseen", "skillupload", "organizerrun", "datapointtype", "datapointrun", "externallink"]
TITLE = 120
CODE_IN_NAME = re.compile(r"\s*[(（](\d{3}[0-9A-Z])[)）]\s*$")  # "Mitsui Fudosan (8801)"


def move(db: Session) -> dict | None:
    """Copy everything over, or do nothing if that was done (or there's nothing old). All or nothing."""
    if db.get(SiteNote, NOTE) is not None:
        return None
    tables = set(inspect(db.connection()).get_table_names())
    counts = {"agents": 0, "outputs": 0, "forecasts": 0, "monitors": 0, "links": 0, "unreadable": 0}
    if {"agent", "output", "monitor"} <= tables:
        _copy(db, tables, counts)
        _let_go(db, tables)
        print("Moved to v2: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    db.add(SiteNote(key=NOTE, value=json.dumps(counts)))
    db.commit()
    return counts


def _rows(db: Session, name: str) -> list[dict]:
    table = Table(name, MetaData(), autoload_with=db.connection(), resolve_fks=False)
    return [dict(row._mapping) for row in db.connection().execute(sql_select(table).order_by(table.c.id))]


def _copy(db: Session, tables: set[str], counts: dict) -> None:
    import agentwork  # here: these import db.py, which imports this file
    import forecasts
    import prices

    agents: dict[int, AgentName] = {}
    for old in _rows(db, "agent"):
        agents[old["id"]] = AgentName(owner_id=old["owner_id"], course_id=old["course_id"], name=old["name"],
                                      old_key_hash=old["api_key_hash"], created_at=as_utc(old["created_at"]))
    db.add_all(agents.values())
    db.flush()
    counts["agents"] = len(agents)

    def owned(old: dict) -> dict:
        agent = agents[old["agent_id"]]
        return {"owner_id": agent.owner_id, "course_id": agent.course_id, "agent_id": agent.id}

    newest: dict[int, AgentForecast | AgentOutput] = {}  # old agent id -> where its data points go
    files: list[tuple[AgentOutput, int]] = []
    for old in _rows(db, "output"):  # oldest first
        when = as_utc(old["created_at"])
        if old["category"].strip().lower() == "forecast" and old["kind"] == "json":
            try:
                sent = json.loads(old["value"])
                value, decision = forecasts.read_value(sent.get("value"))
            except (ValueError, AttributeError):
                value = decision = None
            if value is not None or decision is not None:
                company = " ".join(str(sent.get("target") or "").split())[:120] or "(no company given)"
                code = CODE_IN_NAME.search(company)
                week = str(sent.get("week") or "")
                item = AgentForecast(
                    **owned(old), company=CODE_IN_NAME.sub("", company) or company,
                    stock=prices.clean_stock(code.group(1)) if code else None,
                    week=week if forecasts.monday_of(week) else forecasts.week_of(when), value=value, decision=decision,
                    unit=str(sent.get("unit") or "")[:12], view=str(sent.get("view") or "")[:20].strip(),
                    reason=str(sent.get("why_changed") or "").strip()[:3000] or None,
                    reported_market=forecasts.read_number(sent.get("market")),
                    evidence=agentwork.clean_evidence(sent.get("evidence")), created_at=when)
                db.add(item)
                counts["forecasts"] += 1
                newest[old["agent_id"]] = item
                continue
            counts["unreadable"] += 1  # kept as an ordinary output, so nothing is lost
        item = AgentOutput(**owned(old), kind=agentwork.kind_key(old["category"]), title=_title(old), created_at=when,
                           content_text=None if old["file_id"] else _content(old))
        db.add(item)
        counts["outputs"] += 1
        if old["file_id"]:
            files.append((item, old["file_id"]))
        if not isinstance(newest.get(old["agent_id"]), AgentForecast):
            newest[old["agent_id"]] = item
    db.flush()
    db.add_all(Attachment(file_id=file_id, output_id=item.id) for item, file_id in files)

    monitors = _rows(db, "monitor")
    _move_data_points(monitors, agents, newest)
    for item in newest.values():
        db.add(item)
    taken: set[tuple] = set()
    names = [(agents[m["agent_id"]].owner_id, agents[m["agent_id"]].course_id, m["name"].lower()) for m in monitors]
    for old, key in zip(monitors, names):
        if key[2] in ("data points", "run status"):
            continue
        agent = agents[old["agent_id"]]
        name = old["name"] if names.count(key) == 1 else f"{old['name']} ({agent.name})"
        while (key[0], key[1], name.lower()) in taken:
            name += " 2"
        taken.add((key[0], key[1], name.lower()))
        db.add(AgentMonitor(**owned(old), name=name, value=old["value"], file_id=old["file_id"],
                            updated_at=as_utc(old["updated_at"]), created_at=as_utc(old["created_at"])))
        counts["monitors"] += 1

    if "externallink" in tables:
        for old in _rows(db, "externallink"):
            if old["archived_at"] is None:
                db.add(DashboardLink(created_at=as_utc(old["created_at"]),
                                     **{k: old[k] for k in ("owner_id", "course_id", "url", "kind", "label", "access")}))
                counts["links"] += 1


def _title(old: dict) -> str:
    """An old output had a category but no title: its file's name, its text's
    first line, or its category."""
    if old["kind"] == "file":
        return old["value"][:TITLE]
    if old["kind"] == "text":
        first = next((line.strip(" #*-\t") for line in old["value"].splitlines() if line.strip(" #*-\t")), "")
        return first[:TITLE] or old["category"]
    if old["kind"] == "number":
        return f"{old['category']}: {old['value']}"[:TITLE]
    return old["category"]


def _content(old: dict) -> str:
    if old["kind"] == "json":
        try:
            return json.dumps(json.loads(old["value"]), ensure_ascii=False, indent=2)
        except ValueError:
            pass
    return old["value"]


def _move_data_points(monitors: list[dict], agents: dict[int, AgentName], newest: dict) -> None:
    """Each agent's "Data points" monitor, with those of the agents it `uses`,
    onto its latest forecast or output."""
    declared = {}
    for old in monitors:
        if old["name"].lower() == "data points" and old["kind"] == "json":
            try:
                sent = json.loads(old["value"])
            except ValueError:
                continue
            if isinstance(sent, dict):
                declared[old["agent_id"]] = sent
    by_name = {(a.owner_id, a.course_id, a.name.lower()): old_id for old_id, a in agents.items()}
    for old_id, item in newest.items():
        merged: dict = {}
        queue, seen = [old_id], {old_id}
        while queue:
            current = queue.pop(0)
            sent = declared.get(current)
            if sent is None:
                continue
            for key, value in (datapoints.clean(sent.get("data_points")) or {}).items():
                have = merged.get(key)
                if have is None:
                    merged[key] = value
                elif isinstance(have, list) and isinstance(value, list):
                    known = {name.lower() for name in have}
                    merged[key] = have + [name for name in value if name.lower() not in known]
                else:  # a list and a count, or two counts: only the number can be kept
                    merged[key] = sum(len(v) if isinstance(v, list) else v for v in (have, value))
            agent = agents[current]
            uses = sent.get("uses")
            for ref in uses if isinstance(uses, list) else []:
                used = ref if isinstance(ref, int) else by_name.get((agent.owner_id, agent.course_id, str(ref).strip().lower()))
                if used in agents and agents[used].owner_id == agent.owner_id and used not in seen:
                    seen.add(used)
                    queue.append(used)
        item.data_points = merged or None


def _let_go(db: Session, tables: set[str]) -> None:
    """Postgres refuses to delete a class, member or file that an old table still
    points at. The old tables are only an archive now, so drop those checks
    (their data stays as it is). SQLite doesn't have named checks to drop."""
    connection = db.connection()
    if connection.dialect.name != "postgresql":
        return
    kept = set(SQLModel.metadata.tables)
    inspector = inspect(connection)
    for name in tables.intersection(OLD_TABLES):
        for key in inspector.get_foreign_keys(name):
            if key["referred_table"] in kept and key.get("name"):
                connection.execute(text(f'ALTER TABLE "{name}" DROP CONSTRAINT "{key["name"]}"'))
