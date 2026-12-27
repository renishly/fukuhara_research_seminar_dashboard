"""How members' AI agents send their work: what connector/dashboard_connector.py talks to.

Every request sends the member's upload key in the X-API-Key header, and the
agent's name with the work. The class can be left out when it's clear: the
member's only class, or their only one running now. Replies are JSON.
"""

import json
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import Session, select

import agentwork
from agentwork import Refused
from db import Course, User, get_session
from permissions import course_name, student_is_enrolled
from security import require_upload_key
from uploads import UploadRefused, chosen_files
from web import today_jst

router = APIRouter(prefix="/api/v2", tags=["agents' work"])


def my_classes(db: Session, user: User) -> list[Course]:
    """The member's classes that take agent outputs, newest first."""
    courses = db.exec(select(Course).where(Course.has_agents).order_by(Course.start_month.desc(), Course.id.desc())).all()
    return [course for course in courses if student_is_enrolled(db, user, course)]


def class_for(db: Session, user: User, class_id: int | None) -> Course:
    courses = my_classes(db, user)
    if class_id is not None:
        course = next((c for c in courses if c.id == class_id), None)
        if course is None:
            raise HTTPException(404, "You aren't in a class with that number that takes agent outputs.")
        return course
    month = today_jst().replace(day=1)
    running = [c for c in courses if c.start_month <= month <= c.end_month] or courses
    if len(running) != 1:
        listed = ", ".join(f"{c.id} ({course_name(c)})" for c in courses) or "none"
        raise HTTPException(422, f"Say which class with class_id. Your classes: {listed}.")
    return running[0]


def save(db: Session, user: User, class_id: int | None, agent: str, work) -> dict:
    """Run work(agent) for the named agent and reply with where to see it."""
    course = class_for(db, user, class_id)
    try:
        item = work(agentwork.named_agent(db, user.id, course.id, agent))
        db.commit()
    except Refused as refusal:
        db.rollback()
        raise HTTPException(422, str(refusal))
    except UploadRefused as refusal:
        db.rollback()
        raise HTTPException(413, str(refusal))
    return {"id": item.id, "class_id": course.id, "page": f"/classes/{course.id}/people/{user.id}"}


@router.get("/me")
def who_am_i(user: User = Depends(require_upload_key), db: Session = Depends(get_session)):
    """Whose key this is, and which classes it can send to."""
    return {"name": user.full_name, "classes": [{"id": c.id, "name": course_name(c)} for c in my_classes(db, user)]}


def from_json(raw: str | None, what: str) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        raise HTTPException(422, f"{what} must be JSON")


@router.post("/outputs", status_code=201)
def send_output(agent: str = Form(""), title: str = Form(""), kind: str = Form("report"), text: str = Form(""),
                data_points: str = Form(""), class_id: int | None = Form(None), files: list[UploadFile] | None = File(None),
                user: User = Depends(require_upload_key), db: Session = Depends(get_session)):
    """submit_output(): a report, weekly result or debate, as text and/or files."""
    points = from_json(data_points, "data_points")
    return save(db, user, class_id, agent, lambda maker: agentwork.add_output(
        db, maker, kind, title, agentwork.as_text(text) or None, chosen_files(files), points))


class ForecastIn(BaseModel):
    agent: str
    company: str
    value: Any
    stock: str | None = None
    unit: str = ""
    view: str = ""
    reason: str | None = None
    week: str | None = None  # "2026-W52"; this week if left out
    reported_price: Any = None  # only for what isn't on Yahoo Finance...
    price_name: str | None = None  # ...with a title saying what it is
    evidence: Any = None
    data_points: Any = None
    class_id: int | None = None


@router.post("/forecasts", status_code=201)
def send_forecast(sent: ForecastIn, user: User = Depends(require_upload_key), db: Session = Depends(get_session)):
    """submit_forecast(): this week's forecast of one company."""
    details = sent.model_dump(exclude={"agent", "class_id"})
    return save(db, user, sent.class_id, sent.agent, lambda maker: agentwork.add_forecast(db, maker, **details))


@router.put("/monitors")
def send_monitor(agent: str = Form(""), name: str = Form(""), value: str | None = Form(None),
                 forecast: bool | None = Form(None), company: str = Form(""), stock: str = Form(""),
                 reported_price: str = Form(""), price_name: str = Form(""), class_id: int | None = Form(None),
                 file: UploadFile | None = File(None), user: User = Depends(require_upload_key),
                 db: Session = Depends(get_session)):
    """set_monitor(): a named value (or file) that replaces the one before."""
    return save(db, user, class_id, agent, lambda maker: agentwork.set_monitor(
        db, maker, name, value, file, forecast, company, stock, reported_price, price_name))
