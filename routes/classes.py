"""Home (the classes timeline, your to-do list, what agents made this week),
creating/editing/deleting classes, and the class page.

The class page's tabs: Coursework, Agent outputs, Forecasts and Documents.
The open tab is in the address (?tab=forecasts) so it can be linked and
survives a refresh.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import or_
from sqlmodel import and_, Session, delete, func, select, update

from db import (
    AgentMonitor,
    AgentOutput,
    ClassVisit,
    Course,
    CourseEnrolledGen,
    CourseEnrolledUser,
    CourseHiddenGen,
    CourseHiddenUser,
    Gen,
    Submission,
    User,
    as_utc,
    get_session,
    utc_now,
)
from permissions import (
    MONTH_NAMES,
    can_manage_classes,
    can_submit,
    course_tabs,
    enrolled_gen_ids,
    enrolled_user_ids,
    forget_links,
    hidden_gen_ids,
    hidden_user_ids,
    is_enrolled,
    visible_courses,
)
import agentwork
import forecasts
import progress
from uploads import drive_folder_embed
from routes.common import delete_course, gens_by_id, get_course, not_found, people_by_gen
from security import Viewer, checked_admin, current_viewer, password_matches, require_admin
from timeline import AXIS_HEIGHT, BOX_HEIGHT, DEFAULT_ZOOM, ZOOM_LEVELS, build_timeline, month_number
from web import JST, clean_line, clean_text, form_error, hx_redirect, render, today_jst

router = APIRouter()

MAX_TITLE = 200
MAX_COURSE_DESCRIPTION = 5000
NEW_FOR = timedelta(days=7)  # "New from agents this week"
NEW_SHOWN = 8
OLD_TABS = {"assignments": "coursework", "exams": "coursework", "agents": "outputs"}  # addresses from before v2


# ---------------------------------------------------------------------------
# The timeline
# ---------------------------------------------------------------------------


def first_lines(text: str, count: int = 2) -> str:
    """The first lines of a description, for a timeline box."""
    return "\n".join(text.strip().splitlines()[:count])


def classes_with_new_submissions(db: Session, viewer: Viewer, course_ids: list[int]) -> set[int]:
    """The classes where someone else submitted something since this member
    last opened the class's page (or, if they never have, since they registered).

    Guests have no lasting identity, so they never get notification marks.
    """
    if not viewer.is_member or not course_ids:
        return set()
    # Exam submissions only count in classes that have exams.
    newest = db.exec(
        select(Submission.course_id, func.max(Submission.created_at))
        .join(Course, Course.id == Submission.course_id)
        .where(Submission.course_id.in_(course_ids), Submission.student_id != viewer.id,
               or_(Submission.kind == "assignment", Course.has_exams))
        .group_by(Submission.course_id)
    ).all()
    visits = {visit.course_id: visit.seen_at
              for visit in db.exec(select(ClassVisit).where(ClassVisit.user_id == viewer.id)).all()}
    registered = viewer.user.created_at
    return {course_id for course_id, latest in newest
            if as_utc(latest) > as_utc(visits.get(course_id, registered))}


def mark_class_seen(db: Session, viewer: Viewer, course: Course) -> None:
    """Remember that this member has just opened the class (clears its mark)."""
    if not viewer.is_member:
        return
    now = utc_now()
    seen = db.exec(update(ClassVisit).where(ClassVisit.user_id == viewer.id, ClassVisit.course_id == course.id)
                   .values(seen_at=now))
    if not seen.rowcount:
        db.add(ClassVisit(user_id=viewer.id, course_id=course.id, seen_at=now))
    db.commit()


def timeline_context(db: Session, viewer: Viewer, courses: list[Course], zoom: int, center: float | None) -> dict:
    """Everything the timeline needs: lane layout from timeline.py, plus each
    class's labels and badges for this viewer."""
    today = today_jst()
    layout = build_timeline([(c.id, c.start_month, c.end_month) for c in courses], today, zoom, center)
    by_id = {course.id: course for course in courses}
    this_month = month_number(today)
    unseen = classes_with_new_submissions(db, viewer, list(by_id))
    boxes = [
        {
            "box": box,
            "course": by_id[box.key],
            "lines": first_lines(by_id[box.key].description),
            "enrolled": viewer.is_student and is_enrolled(db, viewer, by_id[box.key]),
            "ended": month_number(by_id[box.key].end_month) < this_month,
            "unseen": box.key in unseen,
        }
        for box in layout.boxes
    ]
    # e.g. "Thu 8 Oct 2026 08:31 JST" (the page keeps the time ticking).
    now = utc_now().astimezone(JST)
    now_label = f"{now:%a} {now.day} {now:%b %Y %H:%M} JST"
    return {"timeline": layout, "boxes": boxes, "zoom_levels": ZOOM_LEVELS, "today": today, "now_label": now_label,
            "axis_height": AXIS_HEIGHT, "box_height": BOX_HEIGHT}


def home_context(db: Session, viewer: Viewer, courses: list[Course]) -> dict:
    """Under the timeline: the viewer's open tasks in classes still running,
    and what agents made in the last week (members only)."""
    context = {}
    if viewer.is_student:
        this_month = today_jst().replace(day=1)
        mine = [c for c in courses if c.end_month >= this_month and is_enrolled(db, viewer, c)]
        tasks = progress.load_tasks(db, viewer, mine)
        done = progress.load_submissions(db, viewer, [c.id for c in mine], viewer.id) if tasks else []
        context |= {"todo": progress.todo_list(tasks, done, viewer.id), "todo_courses": {c.id: c for c in mine}}
    if viewer.is_member:
        shown = [c.id for c in courses if c.has_agents]
        context["new_outputs"] = agentwork.output_lines(
            db, AgentOutput.course_id.in_(shown), AgentOutput.created_at >= utc_now() - NEW_FOR,
            limit=NEW_SHOWN, people=True) if shown else []
        context["outputs_course"] = next((i for i in sorted(shown, reverse=True)), None)
    return context


@router.get("/classes")
def classes_page(request: Request, zoom: int = DEFAULT_ZOOM, viewer: Viewer = Depends(current_viewer),
                 db: Session = Depends(get_session)):
    """Home: every class the viewer can see on a timeline, their to-do list, and this week's agent outputs."""
    courses = visible_courses(db, viewer)
    return render(request, db, viewer, "classes.html", **timeline_context(db, viewer, courses, zoom, None),
                  **home_context(db, viewer, courses))


@router.get("/classes/timeline")
def timeline_fragment(request: Request, zoom: int = DEFAULT_ZOOM, center: float | None = None,
                      viewer: Viewer = Depends(current_viewer), db: Session = Depends(get_session)):
    """The timeline again at another zoom level, keeping `center` (a month number) in the middle."""
    return render(request, db, viewer, "partials/timeline.html", oob=True,
                  **timeline_context(db, viewer, visible_courses(db, viewer), zoom, center))


# ---------------------------------------------------------------------------
# The class form (admins): create and edit
# ---------------------------------------------------------------------------


def add_months(month: date, count: int) -> date:
    number = month_number(month) + count
    return date(number // 12, number % 12 + 1, 1)


def class_form_context(db: Session, course: Course | None, values: dict | None = None,
                       error: str | None = None) -> dict:
    """Data for the class form: every gen and student to choose from, and what's chosen."""
    if values is None:
        if course is None:  # a new class: this month to five months later, nothing chosen
            start = today_jst().replace(day=1)
            values = {"title": "", "description": "", "start": start, "end": add_months(start, 5),
                      "enrolled_gens": set(), "enrolled_users": set(), "hidden_gens": set(),
                      "hidden_users": set(), "hidden_from_guests": False, "has_exams": True, "has_agents": True,
                      "documents_url": ""}
        else:
            values = {"title": course.title or "", "description": course.description,
                      "start": course.start_month, "end": course.end_month,
                      "enrolled_gens": enrolled_gen_ids(db, course), "enrolled_users": enrolled_user_ids(db, course),
                      "hidden_gens": hidden_gen_ids(db, course), "hidden_users": hidden_user_ids(db, course),
                      "hidden_from_guests": course.hidden_from_guests,
                      "has_exams": course.has_exams, "has_agents": course.has_agents,
                      "documents_url": course.documents_url or ""}
    gens = list(db.exec(select(Gen).order_by(Gen.number.desc())).all())
    gen_numbers = {gen.id: gen.number for gen in gens}
    students = sorted(
        db.exec(select(User).where(User.role == "student")).all(),
        key=lambda s: (-gen_numbers.get(s.gen_id, 0), s.full_name.casefold()),
    )
    this_year = today_jst().year
    years = sorted({*range(this_year - 5, this_year + 6), values["start"].year, values["end"].year})
    return {"course": course, "values": values, "error": error, "gens": gens, "gen_numbers": gen_numbers,
            "students": students, "month_names": MONTH_NAMES, "years": years}


def read_month(month: int, year: int) -> date | None:
    if 1 <= month <= 12 and 2000 <= year <= 2100:
        return date(year, month, 1)
    return None


def save_links(db: Session, course: Course, values: dict) -> None:
    """Replace who is enrolled in, and hidden from, this class."""
    for model, column, key in (
        (CourseEnrolledGen, "gen_id", "enrolled_gens"),
        (CourseEnrolledUser, "user_id", "enrolled_users"),
        (CourseHiddenGen, "gen_id", "hidden_gens"),
        (CourseHiddenUser, "user_id", "hidden_users"),
    ):
        db.exec(delete(model).where(model.course_id == course.id))
        for value in values[key]:
            db.add(model(course_id=course.id, **{column: value}))
    forget_links(db)


def read_class_form(db: Session, title, description, start_month, start_year, end_month, end_year,
                    enrolled_gen, enrolled_user, hidden_gen, hidden_user, hidden_from_guests,
                    has_exams, has_agents, documents_url="") -> tuple[dict, str | None]:
    """Tidy and check the class form. Returns (values, error or None)."""
    gen_ids = set(db.exec(select(Gen.id)).all())
    student_ids = set(db.exec(select(User.id).where(User.role == "student")).all())
    description, error = clean_text(description, MAX_COURSE_DESCRIPTION)
    values = {
        "title": clean_line(title), "description": description or "",
        "start": read_month(start_month, start_year), "end": read_month(end_month, end_year),
        "enrolled_gens": {g for g in enrolled_gen if g in gen_ids},
        "enrolled_users": {u for u in enrolled_user if u in student_ids},
        "hidden_gens": {g for g in hidden_gen if g in gen_ids},
        "hidden_users": {u for u in hidden_user if u in student_ids},
        "hidden_from_guests": hidden_from_guests,
        "has_exams": has_exams, "has_agents": has_agents,
        "documents_url": (documents_url or "").strip(),
    }
    if error is None and len(values["title"]) > MAX_TITLE:
        error = f"The title can be at most {MAX_TITLE} characters."
    if error is None and not description:
        error = "The description is required."
    if error is None and (values["start"] is None or values["end"] is None):
        error = "Choose the months the class runs."
    if error is None and values["end"] < values["start"]:
        error = "The class can't end before it starts."
    if error is None and values["documents_url"] and not drive_folder_embed(values["documents_url"]):
        error = "For Documents, paste a Google Drive folder link (https://drive.google.com/drive/folders/...)."
    if values["start"] is None:
        values["start"] = today_jst().replace(day=1)
    if values["end"] is None:
        values["end"] = values["start"]
    return values, error


@router.get("/classes/new")
def new_class_form(request: Request, viewer: Viewer = Depends(require_admin), db: Session = Depends(get_session)):
    """The class form, opened in a pop-up from the timeline's "Create class" button."""
    return render(request, db, viewer, "partials/class_form.html", **class_form_context(db, None))


@router.post("/classes")
def create_class(
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    start_month: int = Form(0), start_year: int = Form(0),
    end_month: int = Form(0), end_year: int = Form(0),
    enrolled_gen: list[int] = Form([]), enrolled_user: list[int] = Form([]),
    hidden_gen: list[int] = Form([]), hidden_user: list[int] = Form([]),
    hidden_from_guests: bool = Form(False),
    has_exams: bool = Form(False), has_agents: bool = Form(False),
    documents_url: str = Form(""),
    viewer: Viewer = Depends(checked_admin),
    db: Session = Depends(get_session),
):
    values, error = read_class_form(db, title, description, start_month, start_year, end_month, end_year,
                                    enrolled_gen, enrolled_user, hidden_gen, hidden_user, hidden_from_guests,
                                    has_exams, has_agents, documents_url)
    if error:
        return render(request, db, viewer, "partials/class_form.html", **class_form_context(db, None, values, error))
    course = Course(title=values["title"] or None, description=values["description"],
                    start_month=values["start"], end_month=values["end"],
                    hidden_from_guests=values["hidden_from_guests"], has_exams=values["has_exams"],
                    has_agents=values["has_agents"], documents_url=values["documents_url"] or None,
                    created_by=viewer.id)
    db.add(course)
    db.flush()
    save_links(db, course, values)
    db.commit()
    return hx_redirect(f"/classes/{course.id}")


@router.get("/classes/{course_id}/edit")
def edit_class_form(request: Request, course_id: int, viewer: Viewer = Depends(require_admin),
                    db: Session = Depends(get_session)):
    course = get_course(db, viewer, course_id)
    return render(request, db, viewer, "partials/class_form.html", **class_form_context(db, course))


@router.post("/classes/{course_id}/edit")
def edit_class(
    request: Request,
    course_id: int,
    title: str = Form(""),
    description: str = Form(""),
    start_month: int = Form(0), start_year: int = Form(0),
    end_month: int = Form(0), end_year: int = Form(0),
    enrolled_gen: list[int] = Form([]), enrolled_user: list[int] = Form([]),
    hidden_gen: list[int] = Form([]), hidden_user: list[int] = Form([]),
    hidden_from_guests: bool = Form(False),
    has_exams: bool = Form(False), has_agents: bool = Form(False),
    documents_url: str = Form(""),
    viewer: Viewer = Depends(checked_admin),
    db: Session = Depends(get_session),
):
    course = get_course(db, viewer, course_id)
    values, error = read_class_form(db, title, description, start_month, start_year, end_month, end_year,
                                    enrolled_gen, enrolled_user, hidden_gen, hidden_user, hidden_from_guests,
                                    has_exams, has_agents, documents_url)
    if error:
        return render(request, db, viewer, "partials/class_form.html", **class_form_context(db, course, values, error))
    course.title = values["title"] or None
    course.description = values["description"]
    course.start_month, course.end_month = values["start"], values["end"]
    course.hidden_from_guests = values["hidden_from_guests"]
    # Switching a tab off only hides it; its exams, submissions and agents are
    # kept and come back if it's switched on again.
    course.has_exams, course.has_agents = values["has_exams"], values["has_agents"]
    course.documents_url = values["documents_url"] or None
    db.add(course)
    save_links(db, course, values)
    db.commit()
    return hx_redirect(f"/classes/{course.id}")


@router.post("/classes/{course_id}/delete")
def remove_class(course_id: int, password: str = Form(""), viewer: Viewer = Depends(checked_admin),
                 db: Session = Depends(get_session)):
    """Delete a class and everything in it. Needs the admin's own password."""
    course = get_course(db, viewer, course_id)
    if not password_matches(password, viewer.user.password_hash):
        return form_error("Your password is incorrect. Nothing was deleted.")
    delete_course(db, course)
    db.commit()
    return hx_redirect("/classes")


# ---------------------------------------------------------------------------
# The class page and its tabs
# ---------------------------------------------------------------------------


def enrolment_summary(db: Session, course: Course) -> str:
    """e.g. "Gen 9, Gen 10 + 2 students" (or "Nobody enrolled yet")."""
    gen_ids, user_ids = enrolled_gen_ids(db, course), enrolled_user_ids(db, course)
    gens = gens_by_id(db)
    parts = ", ".join(f"Gen {n}" for n in sorted(gens[g].number for g in gen_ids if g in gens))
    # Students enrolled by name who aren't already covered by an enrolled gen.
    extra = db.exec(select(func.count(User.id)).where(User.id.in_(user_ids), or_(
        User.gen_id.is_(None), User.gen_id.not_in(gen_ids)))).one() if user_ids else 0
    if extra:
        students = f"{extra} student{'s' if extra != 1 else ''}"
        parts = f"{parts} + {students}" if parts else students
    return parts or "Nobody enrolled yet"


def coursework_tab(db: Session, viewer: Viewer, course: Course) -> dict:
    """Assignments and exams together: your to-do list and everyone's status."""
    tasks = progress.load_tasks(db, viewer, [course])
    submissions = progress.load_submissions(db, viewer, [course.id])
    people = [person for group in people_by_gen(db, viewer, course) for person in group.people]
    context = {"tasks": tasks, "rows": progress.status_rows(people, tasks, submissions) if viewer.is_member else [],
               "gens": gens_by_id(db), "todo_courses": {course.id: course}}
    if is_enrolled(db, viewer, course) and viewer.is_student:
        context["todo"] = progress.todo_list(tasks, submissions, viewer.id)
    return context


def outputs_tab(db: Session, viewer: Viewer, course: Course) -> dict:
    """ "Whose agents?": everyone in the class, with how much their agents made and the latest."""
    amounts: dict[int, dict[str, int]] = {}
    latest: dict[int, tuple] = {}
    for owner_id, kind, count in db.exec(
        select(AgentOutput.owner_id, AgentOutput.kind, func.count(AgentOutput.id))
        .where(AgentOutput.course_id == course.id).group_by(AgentOutput.owner_id, AgentOutput.kind)
    ).all():
        amounts.setdefault(owner_id, {})[kind] = count
    for owner_id, count in db.exec(select(AgentMonitor.owner_id, func.count(AgentMonitor.id))
                                   .where(AgentMonitor.course_id == course.id, AgentMonitor.hidden.is_(False))
                                   .group_by(AgentMonitor.owner_id)).all():
        amounts.setdefault(owner_id, {})["monitor"] = count
    if viewer.is_member:
        newest = select(AgentOutput.owner_id, func.max(AgentOutput.created_at).label("at")).where(
            AgentOutput.course_id == course.id).group_by(AgentOutput.owner_id).subquery()
        for owner_id, title, when in db.exec(
            select(AgentOutput.owner_id, AgentOutput.title, AgentOutput.created_at).join(newest, and_(
                newest.c.owner_id == AgentOutput.owner_id, newest.c.at == AgentOutput.created_at))
            .where(AgentOutput.course_id == course.id)
        ).all():
            latest[owner_id] = (title, when)
    return {"groups": people_by_gen(db, viewer, course), "amounts": amounts, "latest": latest}


def forecasts_tab(db: Session, viewer: Viewer, course: Course) -> dict:
    """Every member's forecasts, week by week, beside the market."""
    found = forecasts.rows(db, forecasts.load(db, course.id))
    by_person: dict[int, list] = {}
    for row in found:
        by_person.setdefault(row.owner_id, []).append(row)
    people = [person for group in people_by_gen(db, viewer, course) for person in group.people]
    return {"people": people, "by_person": by_person, "weeks": forecasts.last_weeks(forecasts.MAX_WEEKS), "rows": found}


def tab_context(db: Session, viewer: Viewer, course: Course, tab: str) -> dict:
    """One tab's content (404 for a tab this class doesn't have)."""
    tabs = course_tabs(course, viewer)
    if tab not in tabs:
        raise not_found()
    context = {"course": course, "tab": tab, "tabs": tabs, "can_manage": can_manage_classes(viewer),
               "can_submit": can_submit(db, viewer, course)}
    if tab == "coursework":
        return context | coursework_tab(db, viewer, course)
    if tab == "outputs":
        return context | outputs_tab(db, viewer, course)
    if tab == "forecasts":
        return context | forecasts_tab(db, viewer, course)
    return context | {"documents_embed": drive_folder_embed(course.documents_url)}


@router.get("/classes/{course_id}")
def class_page(request: Request, course_id: int, tab: str | None = None, viewer: Viewer = Depends(current_viewer),
               db: Session = Depends(get_session)):
    course = get_course(db, viewer, course_id)
    tab = OLD_TABS.get(tab, tab)
    if tab not in course_tabs(course, viewer):
        tab = "coursework"
    context = tab_context(db, viewer, course, tab)
    summary = enrolment_summary(db, course)
    page = render(request, db, viewer, "class.html", summary=summary,
                  ended=month_number(course.end_month) < month_number(today_jst()), **context)
    mark_class_seen(db, viewer, course)
    return page
