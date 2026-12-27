"""One place answering "can this viewer see / do X in this class?".

Every route asks these functions on the server before showing or changing
anything. Hiding a button in a template is only a convenience: the real
protection is here.

The rules, in short:
  - Admins see every class and manage classes, assignments and exams.
  - Students see every class except those hidden from them (by gen or by
    name). A class they're enrolled in is always visible (enrolment wins).
  - Guests see every class not marked "Hidden from guests", and inside it
    only assignments, exams and submissions ticked "Visible to guests".
  - Only a submission's own student can change it, and only the member whose
    agent made something can change that.
  - What agents produced, forecasts and documents are for members only.
"""

from datetime import date

from sqlalchemy import literal, or_, union_all
from sqlmodel import Session, select

from db import (
    AgentMonitor,
    AgentOutput,
    Attachment,
    Course,
    CourseEnrolledGen,
    CourseEnrolledUser,
    CourseHiddenGen,
    CourseHiddenUser,
    Gen,
    StoredFile,
    Submission,
    Task,
    User,
)
from security import Viewer

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
KINDS = {"assignments": "assignment", "exams": "exam"}  # address part -> Task/Submission kind


# ---------------------------------------------------------------------------
# Names and labels
# ---------------------------------------------------------------------------


def month_label(month: date) -> str:
    """e.g. "Apr 2026"."""
    return f"{MONTH_NAMES[month.month - 1]} {month.year}"


def timespan_label(course: Course) -> str:
    """e.g. "Apr 2026 – Sep 2026", or just "Apr 2026" for a one-month class."""
    if course.start_month == course.end_month:
        return month_label(course.start_month)
    return f"{month_label(course.start_month)} – {month_label(course.end_month)}"


def course_name(course: Course) -> str:
    """A class's display name: its title, or its timespan if it has none."""
    return (course.title or "").strip() or timespan_label(course)


TAB_NAMES = {"coursework": "Coursework", "outputs": "Agent outputs", "forecasts": "Forecasts", "documents": "Documents"}


def course_tabs(course: Course, viewer: Viewer) -> list[str]:
    """The class page's tabs: Coursework always; Agent outputs (and Forecasts,
    for members) if switched on; Documents (members) if the class has a shared
    Drive folder."""
    tabs = ["coursework"]
    if course.has_agents:
        tabs += ["outputs", "forecasts"] if viewer.is_member else ["outputs"]
    if course.documents_url and viewer.is_member:
        tabs.append("documents")
    return tabs


def kind_switched_on(course: Course, kind: str) -> bool:
    """Assignments always exist; exams only in classes that have them."""
    return kind == "assignment" or (kind == "exam" and course.has_exams)


def gen_label(gen: Gen | None) -> str:
    return f"Gen {gen.number}" if gen else ""


# ---------------------------------------------------------------------------
# Enrolment and visibility of classes
# ---------------------------------------------------------------------------


LINKS = {"enrolled_gen": CourseEnrolledGen.gen_id, "enrolled_user": CourseEnrolledUser.user_id,
         "hidden_gen": CourseHiddenGen.gen_id, "hidden_user": CourseHiddenUser.user_id}


def _links(db: Session) -> dict[tuple[str, int], set[int]]:
    """Who is enrolled in and hidden from every class: {(link, class id): ids}.
    One lookup for all four tables, kept for the rest of this request."""
    if "course_links" not in db.info:
        found: dict[tuple[str, int], set[int]] = {}
        parts = [select(literal(name).label("link"), column.class_.course_id.label("course_id"), column.label("who"))
                 for name, column in LINKS.items()]
        for name, course_id, who in db.exec(union_all(*parts)).all():
            found.setdefault((name, course_id), set()).add(who)
        db.info["course_links"] = found
    return db.info["course_links"]


def forget_links(db: Session) -> None:
    """Call after changing who is enrolled or hidden."""
    db.info.pop("course_links", None)


def enrolled_gen_ids(db: Session, course: Course) -> set[int]:
    return _links(db).get(("enrolled_gen", course.id), set())


def enrolled_user_ids(db: Session, course: Course) -> set[int]:
    return _links(db).get(("enrolled_user", course.id), set())


def hidden_gen_ids(db: Session, course: Course) -> set[int]:
    return _links(db).get(("hidden_gen", course.id), set())


def hidden_user_ids(db: Session, course: Course) -> set[int]:
    return _links(db).get(("hidden_user", course.id), set())


def student_is_enrolled(db: Session, student: User, course: Course) -> bool:
    """Enrolled by gen or by name. Gen enrolment is "live": checked now, so a
    student who registers later into an enrolled gen is enrolled too."""
    if student.role != "student":
        return False
    return student.gen_id in enrolled_gen_ids(db, course) or student.id in enrolled_user_ids(db, course)


def is_enrolled(db: Session, viewer: Viewer, course: Course) -> bool:
    """Admins count as enrolled everywhere (but they get no student cell)."""
    if viewer.is_admin:
        return True
    return viewer.is_student and student_is_enrolled(db, viewer.user, course)


def can_view_course(db: Session, viewer: Viewer, course: Course) -> bool:
    if viewer.is_admin:
        return True
    if viewer.is_guest:
        return not course.hidden_from_guests
    if student_is_enrolled(db, viewer.user, course):
        return True  # enrolment wins over hiding
    hidden = viewer.user.gen_id in hidden_gen_ids(db, course) or viewer.user.id in hidden_user_ids(db, course)
    return not hidden


def visible_courses(db: Session, viewer: Viewer) -> list[Course]:
    courses = db.exec(select(Course).order_by(Course.start_month, Course.id)).all()
    return [course for course in courses if can_view_course(db, viewer, course)]


def enrolled_students(db: Session, course: Course) -> list[User]:
    """Every student enrolled in a class (by gen or by name)."""
    gen_ids, user_ids = enrolled_gen_ids(db, course), enrolled_user_ids(db, course)
    return list(db.exec(select(User).where(User.role == "student", or_(User.gen_id.in_(gen_ids),
                                                                       User.id.in_(user_ids)))).all())


def can_manage_classes(viewer: Viewer) -> bool:
    """Create, edit and delete classes, assignments and exams."""
    return viewer.is_admin


def can_submit(db: Session, viewer: Viewer, course: Course) -> bool:
    """Enrolled students submit coursework, and add what their agents made."""
    return viewer.is_student and student_is_enrolled(db, viewer.user, course)


# ---------------------------------------------------------------------------
# Assignments, exams and submissions
# ---------------------------------------------------------------------------


def can_see_task(viewer: Viewer, task: Task) -> bool:
    """Members see every task of a class they can view; guests only ticked ones."""
    return viewer.is_member or task.guest_visible


def can_see_submission(viewer: Viewer, submission: Submission) -> bool:
    """Members see every submission (with its content); guests only ticked ones."""
    return viewer.is_member or submission.guest_visible


def can_edit_submission(viewer: Viewer, submission: Submission) -> bool:
    """Only the student who made it, not even admins."""
    return viewer.is_student and viewer.id == submission.student_id


def can_delete_submission(viewer: Viewer, submission: Submission) -> bool:
    """Its student, or an admin (moderation)."""
    return can_edit_submission(viewer, submission) or viewer.is_admin


# ---------------------------------------------------------------------------
# What agents produced
# ---------------------------------------------------------------------------


def can_see_agent_work(db: Session, viewer: Viewer, course: Course | None) -> bool:
    """Members who can view the class. Guests only see who has how much."""
    return (viewer.is_member and course is not None and course.has_agents
            and can_view_course(db, viewer, course))


def can_change_agent_work(viewer: Viewer, item) -> bool:
    """Only the member whose agent it is can change it."""
    return viewer.is_student and viewer.id == item.owner_id


def can_delete_agent_work(viewer: Viewer, item) -> bool:
    """Its member, or an admin (moderation)."""
    return can_change_agent_work(viewer, item) or viewer.is_admin


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def can_download_file(db: Session, viewer: Viewer, stored: StoredFile) -> bool:
    """May this viewer download this stored file? Decided by what the file belongs to."""

    def course_ok(course_id: int, kind: str) -> bool:
        # A switched-off Exams tab hides its files too (they come back if it's switched on again).
        course = db.get(Course, course_id)
        return course is not None and kind_switched_on(course, kind) and can_view_course(db, viewer, course)

    attachment = db.exec(select(Attachment).where(Attachment.file_id == stored.id)).first()
    if attachment is not None:
        task = db.get(Task, attachment.task_id) if attachment.task_id else None
        if task is not None:
            return course_ok(task.course_id, task.kind) and can_see_task(viewer, task)
        submission = db.get(Submission, attachment.submission_id) if attachment.submission_id else None
        if submission is not None:
            return course_ok(submission.course_id, submission.kind) and can_see_submission(viewer, submission)
        output = db.get(AgentOutput, attachment.output_id) if attachment.output_id else None
        return output is not None and can_see_agent_work(db, viewer, db.get(Course, output.course_id))

    monitor = db.exec(select(AgentMonitor).where(AgentMonitor.file_id == stored.id)).first()
    if monitor is not None:
        if monitor.hidden and viewer.id != monitor.owner_id:
            return False
        return can_see_agent_work(db, viewer, db.get(Course, monitor.course_id))

    return False  # not attached to anything: nobody
