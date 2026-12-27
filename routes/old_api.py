"""For agents that still use the connector from before v2, with their own key.

What they send as outputs and monitors keeps arriving on their member's page.
Everything else that connector does (check-ins, activity, commands, messages,
the inbox) is accepted and ignored, so those agents don't stop with an error;
it's about running the agent, which is on Redang now. Remove this file once
everyone has moved to an upload key.
"""

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import Session

import agentwork
import forecasts
from agentwork import Refused
from db import AgentName, get_session
from move_from_v1 import CODE_IN_NAME
from security import require_old_agent
from uploads import UploadRefused
from web import clean_line

router = APIRouter(prefix="/api", tags=["older agents"], include_in_schema=False)
IGNORED_MONITORS = {"run status", "data points"}


def saved(db: Session, work) -> Any:
    try:
        item = work()
        db.commit()
        return item
    except (Refused, UploadRefused) as refusal:
        db.rollback()
        raise HTTPException(413 if isinstance(refusal, UploadRefused) else 422, str(refusal))


class OutputIn(BaseModel):
    category: str
    content: Any


@router.post("/outputs", status_code=201)
def old_output(sent: OutputIn, agent: AgentName = Depends(require_old_agent), db: Session = Depends(get_session)):
    """output(content, category). A "Forecast" in the old format becomes a forecast."""
    category, content = clean_line(sent.category)[:50] or "Output", sent.content
    if content is None:
        raise HTTPException(422, "content can't be empty")
    if category.lower() == "forecast" and isinstance(content, dict) and forecasts.read_value(content.get("value")) != (None, None):
        company = clean_line(str(content.get("target") or ""))[:120] or "(no company given)"
        code = CODE_IN_NAME.search(company)
        week = str(content.get("week") or "")

        def forecast():
            item = agentwork.add_forecast(
                db, agent, CODE_IN_NAME.sub("", company) or company, content["value"], stock=code.group(1) if code else None,
                unit=content.get("unit"), view=content.get("view"), reason=content.get("why_changed"),
                week=week if forecasts.monday_of(week) else None, evidence=content.get("evidence"))
            item.reported_market = forecasts.read_number(content.get("market"))  # (without a title: "Reported price")
            return item

        item = saved(db, forecast)
        return {"id": item.id, "category": category}

    def work():
        text = agentwork.as_text(content)
        first = next((line.strip(" #*-\t") for line in text.splitlines() if line.strip(" #*-\t")), "")
        title = first[:120] if isinstance(content, str) and first else category
        return agentwork.add_output(db, agent, category, title, text, [])

    return {"id": saved(db, work).id, "category": category}


@router.post("/outputs/file", status_code=201)
def old_file_output(category: str = Form(...), file: UploadFile = File(...),
                    agent: AgentName = Depends(require_old_agent), db: Session = Depends(get_session)):
    item = saved(db, lambda: agentwork.add_output(db, agent, category, (file.filename or category)[:120], None, [file]))
    return {"id": item.id, "category": category}


class MonitorIn(BaseModel):
    name: str
    content: Any = None


@router.put("/monitors")
def old_monitor(sent: MonitorIn, agent: AgentName = Depends(require_old_agent), db: Session = Depends(get_session)):
    applied = sent.content is not None and clean_line(sent.name).lower() not in IGNORED_MONITORS
    if applied:
        saved(db, lambda: agentwork.set_monitor(db, agent, sent.name, sent.content))
    return {"name": sent.name, "applied": applied}


@router.post("/monitors/file")
def old_file_monitor(name: str = Form(...), file: UploadFile = File(...), agent: AgentName = Depends(require_old_agent),
                     db: Session = Depends(get_session)):
    saved(db, lambda: agentwork.set_monitor(db, agent, name, file=file))
    return {"name": name, "filename": file.filename, "applied": True}


@router.post("/state")
def old_check_in(agent: AgentName = Depends(require_old_agent)):
    """Never paused, and nothing waiting."""
    return {"paused": False, "accepts_messages": False, "accepts_inbox": False, "inbox_waiting": 0, "check_in_every": None}


@router.post("/events", status_code=201)
def old_activity(agent: AgentName = Depends(require_old_agent)):
    return {"id": 0, "ignored": True}


@router.get("/commands")
@router.get("/inbox")
def old_nothing_waiting(agent: AgentName = Depends(require_old_agent)):
    return []
