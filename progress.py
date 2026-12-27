"""Who has handed in what: each member's to-do list and the status table.

A submission counts for an assignment (or exam) when the student linked it to
that task on the submit form. For each student and task:

  on_time   a linked submission made (or last edited) by the due time
  late      only linked submissions after the due time
  missing   nothing linked, and the due time has passed
  pending   nothing linked yet, and it isn't due yet
"""

from datetime import datetime

from sqlalchemy.orm import defer
from sqlmodel import Session, select

from db import Course, Submission, Task, User, as_utc, utc_now
from permissions import can_see_submission, can_see_task, kind_switched_on
from security import Viewer
from web import DUE_SOON, is_late


def load_tasks(db: Session, viewer: Viewer, courses: list[Course]) -> list[Task]:
    """These classes' assignments and exams the viewer may see (without their
    text), by due time."""
    by_id = {course.id: course for course in courses}
    if not by_id:
        return []
    tasks = db.exec(select(Task).options(defer(Task.content_text)).where(Task.course_id.in_(by_id))
                    .order_by(Task.due_at, Task.id)).all()
    return [t for t in tasks if kind_switched_on(by_id[t.course_id], t.kind) and can_see_task(viewer, t)]


def load_submissions(db: Session, viewer: Viewer, course_ids: list[int], student_id: int | None = None) -> list[Submission]:
    """Submissions in these classes the viewer may see (without their text), newest first."""
    if not course_ids:
        return []
    statement = select(Submission).options(defer(Submission.content_text)).where(Submission.course_id.in_(course_ids))
    if student_id is not None:
        statement = statement.where(Submission.student_id == student_id)
    found = db.exec(statement.order_by(Submission.created_at.desc(), Submission.id.desc())).all()
    return [s for s in found if can_see_submission(viewer, s)]


def status_of(submissions: list[Submission], task: Task, now: datetime) -> str:
    """One student's status for one task, from their submissions linked to it."""
    if submissions:
        return "late" if all(is_late(s, task) for s in submissions) else "on_time"
    return "missing" if now > as_utc(task.due_at) else "pending"


def todo_list(tasks: list[Task], submissions: list[Submission], student_id: int, now: datetime | None = None) -> dict:
    """One student's tasks: {"open": what's left, soonest first, "done": handed in, latest first}."""
    now = now or utc_now()
    linked: dict[int, list[Submission]] = {}
    for submission in submissions:
        if submission.student_id == student_id and submission.task_id:
            linked.setdefault(submission.task_id, []).append(submission)
    result = {"open": [], "done": []}
    for task in tasks:
        status = status_of(linked.get(task.id, []), task, now)
        if status in ("on_time", "late"):
            result["done"].insert(0, {"task": task, "status": status})
        else:
            left = as_utc(task.due_at) - now
            urgency = "overdue" if status == "missing" else "soon" if left <= DUE_SOON else "upcoming"
            result["open"].append({"task": task, "urgency": urgency})
    return result


def status_rows(people: list[User], tasks: list[Task], submissions: list[Submission],
                now: datetime | None = None) -> list[dict]:
    """The status table: a row per student, a status per task."""
    now = now or utc_now()
    linked: dict[tuple[int, int], list[Submission]] = {}
    for submission in submissions:
        if submission.task_id:
            linked.setdefault((submission.student_id, submission.task_id), []).append(submission)
    return [{"student": person, "cells": [(task.kind, status_of(linked.get((person.id, task.id), []), task, now))
                                          for task in tasks]} for person in people]
