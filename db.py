"""Database setup and table definitions.

Every table is a Python class below (SQLModel turns each into a database
table). Times are always stored in UTC; pages show them in Japan time (JST).

The main groups of tables:
  - People:     Gen, User, LoginSession
  - Classes:    Course (a "class"), the four Course...Gen/User link tables,
                Task (an assignment or exam) and Submission
  - Files:      StoredFile (the file itself lives in file storage, see
                storage.py) and Attachment
  - Agents' work: AgentName, AgentOutput, AgentForecast, AgentMonitor, and
                MarketPrice. Everything belongs to a member.
  - The rest:   DashboardLink, ChatMessage, Alumnus, AlumnusContact, SiteNote
"""

import os
from datetime import date, datetime, timezone
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import JSON, Column, Text, UniqueConstraint, inspect, text
from sqlmodel import Field, Session, SQLModel, create_engine, select

# Load secrets from the .env file into environment variables. This lives here
# because db.py is the first of our modules to need them (DATABASE_URL below).
# The tests set SEMINAR_TESTING=1 so they never read your real .env file.
if os.getenv("SEMINAR_TESTING") != "1":
    load_dotenv()


def utc_now() -> datetime:
    """Current time in UTC. Used as the default for created_at columns."""
    return datetime.now(timezone.utc)


def as_utc(moment: datetime) -> datetime:
    """The same moment in UTC. SQLite forgets time zones, and we only ever
    store UTC, so a time without a zone is taken to be UTC already."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


class Gen(SQLModel, table=True):
    """A seminar generation ("Gen 9"). Every student belongs to one."""

    id: int | None = Field(default=None, primary_key=True)
    number: int = Field(unique=True, index=True)
    # The next guest placeholder number in this gen ("Gen 9 Student 7").
    # It only ever goes up, so a number is never given to a second student.
    next_guest_number: int = 1
    created_at: datetime = Field(default_factory=utc_now)


class User(SQLModel, table=True):
    """An admin or student account."""

    id: int | None = Field(default=None, primary_key=True)
    login_id: str = Field(unique=True, index=True)  # always stored lower-case
    full_name: str  # display name only (two people can share one)
    role: str  # "admin" or "student"
    gen_id: int | None = Field(default=None, foreign_key="gen.id")  # students only
    password_hash: str
    # When the password last changed (set at registration too).
    credentials_changed_at: datetime = Field(default_factory=utc_now)
    # Guests see "Gen 9 Student 7" instead of a student's name (see names.py).
    guest_number: int | None = None
    # Other ways this student's name is written (romaji, a nickname...), one
    # per line. Only used to hide names from guests; never shown to others.
    other_names: str | None = None
    # This member's upload key, which their AI agents send their work with: a
    # fingerprint (SHA-256) to recognise it, and an encrypted copy for "View key".
    upload_key_hash: str | None = Field(default=None, index=True)
    upload_key_encrypted: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class LoginSession(SQLModel, table=True):
    """One signed-in device (or one guest visit).

    The browser keeps a long random token in a cookie; only its fingerprint
    (SHA-256) is stored here, so a copied database can't be used to sign in.
    Deleting the row signs that device out straight away.
    """

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True, index=True)
    user_id: int | None = Field(default=None, foreign_key="user.id", index=True)  # None for guests
    is_guest: bool = False
    expires_at: datetime
    # Every form and button on the site sends this back (see security.py).
    csrf_token: str
    created_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# Classes and coursework
# ---------------------------------------------------------------------------


class Course(SQLModel, table=True):
    """A class of the seminar. (Named Course because `class` is a Python keyword.)"""

    id: int | None = Field(default=None, primary_key=True)
    title: str | None = None  # optional; see course_name() in permissions.py
    description: str
    start_month: date  # always the 1st day of the month
    end_month: date  # always the 1st day of the month, never before start_month
    hidden_from_guests: bool = False
    # Which tabs the class has besides Assignments (which every class has).
    # Classes from before these existed get True, i.e. all three tabs.
    has_exams: bool = True
    has_agents: bool = True
    # A shared Google Drive folder for the class's documents (Ngoc): shown in a
    # "Documents" tab. None = no such tab.
    documents_url: str | None = None
    created_by: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)


# Who is enrolled in, or hidden from, a class: whole gens or single students.
# Each row says "this gen/student is enrolled in/hidden from this class".


class CourseEnrolledGen(SQLModel, table=True):
    course_id: int = Field(foreign_key="course.id", primary_key=True)
    gen_id: int = Field(foreign_key="gen.id", primary_key=True)


class CourseEnrolledUser(SQLModel, table=True):
    course_id: int = Field(foreign_key="course.id", primary_key=True)
    user_id: int = Field(foreign_key="user.id", primary_key=True)


class CourseHiddenGen(SQLModel, table=True):
    course_id: int = Field(foreign_key="course.id", primary_key=True)
    gen_id: int = Field(foreign_key="gen.id", primary_key=True)


class CourseHiddenUser(SQLModel, table=True):
    course_id: int = Field(foreign_key="course.id", primary_key=True)
    user_id: int = Field(foreign_key="user.id", primary_key=True)


class ClassVisit(SQLModel, table=True):
    """When a member last opened a class's page.

    Submissions made after this (by someone else) are "new" for that member,
    and the class gets a notification mark on the timeline until they open it.
    """

    user_id: int = Field(foreign_key="user.id", primary_key=True)
    course_id: int = Field(foreign_key="course.id", primary_key=True)
    seen_at: datetime = Field(default_factory=utc_now)


class StoredFile(SQLModel, table=True):
    """A file kept in file storage (Supabase Storage or ./local_files/).

    Only these details are in the database; the bytes are in file storage,
    because the free database is small and turns read-only when full.
    """

    id: int | None = Field(default=None, primary_key=True)
    storage_path: str = Field(unique=True)  # where storage.py keeps it
    filename: str  # the name it was uploaded with
    content_type: str
    size: int  # bytes
    uploaded_by: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)


class Task(SQLModel, table=True):
    """An assignment or an exam, posted by an admin."""

    id: int | None = Field(default=None, primary_key=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    kind: str  # "assignment" or "exam"
    title: str
    description: str | None = None
    due_at: datetime  # UTC (entered in JST on the form)
    # The content: text OR files (in Attachment), never both.
    content_text: str | None = None
    file_id: int | None = Field(default=None, foreign_key="storedfile.id")  # legacy: moved to Attachment
    # Unticked: guests don't see it at all.
    guest_visible: bool = False
    created_by: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)
    edited_at: datetime | None = None


class Submission(SQLModel, table=True):
    """A student's submission in the Assignments or Exams tab of a class."""

    id: int | None = Field(default=None, primary_key=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    kind: str  # "assignment" or "exam"
    student_id: int = Field(foreign_key="user.id", index=True)
    title: str | None = None
    description: str | None = None
    # Optional link to a Task of the same class and kind.
    task_id: int | None = Field(default=None, foreign_key="task.id")
    content_text: str | None = None  # text OR files (in Attachment), never both
    file_id: int | None = Field(default=None, foreign_key="storedfile.id")  # legacy: moved to Attachment
    guest_visible: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    edited_at: datetime | None = None


class Attachment(SQLModel, table=True):
    """One file of an assignment or exam (task_id), a submission (submission_id)
    or an agent's output (output_id). Each can have several; position keeps
    them in the order they were added."""

    id: int | None = Field(default=None, primary_key=True)
    task_id: int | None = Field(default=None, foreign_key="task.id", index=True)
    submission_id: int | None = Field(default=None, foreign_key="submission.id", index=True)
    output_id: int | None = Field(default=None, foreign_key="agentoutput.id", index=True)
    file_id: int = Field(foreign_key="storedfile.id", unique=True)
    position: int = 0


# ---------------------------------------------------------------------------
# What members' AI agents produced
#
# About the agents themselves (skills, tools, runs) is on Redang. This site
# only keeps what they made, always tied to the member they work for.
# ---------------------------------------------------------------------------


class AgentName(SQLModel, table=True):
    """An AI agent of one member in one class: only its name and, if the
    member wants, the address of its page on Redang."""

    __table_args__ = (UniqueConstraint("owner_id", "course_id", "name"),)

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    name: str
    redang_url: str | None = None
    # From before v2, when every agent had its own key: that key still works
    # for sending outputs and monitors (routes/old_api.py).
    old_key_hash: str | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=utc_now)


class AgentOutput(SQLModel, table=True):
    """A report, weekly result or debate an agent produced. Its content is
    text, files (in Attachment), or both."""

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    agent_id: int = Field(foreign_key="agentname.id", index=True)
    kind: str  # "report", "weekly" or "debate"
    title: str
    content_text: str | None = Field(default=None, sa_column=Column(Text))
    # Data points it used: {type: [names]} or {type: count} (see datapoints.py)
    data_points: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utc_now, index=True)


class AgentForecast(SQLModel, table=True):
    """One forecast of one company. The newest one in a week counts for that week."""

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    agent_id: int = Field(foreign_key="agentname.id", index=True)
    company: str
    stock: str | None = None  # the stock code, e.g. "7203": the site looks its price up (prices.py)
    week: str  # "2026-W52"
    value: float | None = None  # the forecast price...
    decision: str | None = None  # ...or a decision in words ("Yes")
    unit: str = ""
    view: str = ""  # "Overweight", "Neutral", "Underweight" or the agent's own word
    reason: str | None = Field(default=None, sa_column=Column(Text))  # why it changed
    # Only for what isn't on Yahoo Finance: its price as the agent reported it,
    # and what that price is ("Average asking rent").
    reported_market: float | None = None
    reported_name: str | None = None
    evidence: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))  # [{"title", "url"}]
    data_points: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utc_now, index=True)


class AgentMonitor(SQLModel, table=True):
    """A named value of one member that is always the newest: sending it again
    replaces it."""

    __table_args__ = (UniqueConstraint("owner_id", "course_id", "name"),)

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    agent_id: int = Field(foreign_key="agentname.id", index=True)
    name: str
    value: str = Field(sa_column=Column(Text, nullable=False))  # text, or the file's name
    file_id: int | None = Field(default=None, foreign_key="storedfile.id")
    # Marked by the agent or its member as their forecast: at most one per
    # member and class. `history` is then what the graph of `company` shows.
    is_forecast: bool = False
    company: str | None = None
    stock: str | None = None
    # The last number of each week: {"2026-W52": [1240.0, "JPY", when it was set]};
    # then, if the agent reported one, the price to compare with and its title.
    history: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    # Its member's own order (None: not placed yet, so after the placed ones),
    # and whether they hid it: then only they see it, to unhide it.
    position: int | None = None
    hidden: bool = False
    updated_at: datetime = Field(default_factory=utc_now)
    created_at: datetime = Field(default_factory=utc_now)


class MarketPrice(SQLModel, table=True):
    """A stock's closing price on one day, from Yahoo Finance (prices.py)."""

    symbol: str = Field(primary_key=True)  # e.g. "7203.T"
    day: date = Field(primary_key=True)
    close: float
    currency: str = ""
    fetched_at: datetime = Field(default_factory=utc_now)


class DashboardLink(SQLModel, table=True):
    """A place outside the site where a member's work lives (their own site, a
    repository, a document), listed at the bottom of their page in a class."""

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    course_id: int = Field(foreign_key="course.id", index=True)
    url: str
    kind: str  # "site", "artifact", "market", "repo" or "document"
    label: str
    access: str  # who can open it, as its owner says: "public", "keio" or "owner"
    created_at: datetime = Field(default_factory=utc_now)


class SiteNote(SQLModel, table=True):
    """A small fact the site remembers about itself, e.g. that the data from
    before v2 was moved (move_from_v1.py)."""

    key: str = Field(primary_key=True)
    value: str = ""


# ---------------------------------------------------------------------------
# Chat and OB/OG
# ---------------------------------------------------------------------------


class ChatMessage(SQLModel, table=True):
    """One message of a member's conversation with the seminar chat (assistant.py)."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    role: str  # "user" or "assistant"
    content: str = Field(sa_column=Column(Text, nullable=False))
    # The answer's sources: [{"kind", "title", "url"}], cited as [1], [2]...
    sources: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))
    note: str = ""  # why an answer has no AI text (e.g. the daily budget is used up)
    used_ai: bool = False  # this answer used one OpenRouter request
    tokens: int = 0  # tokens it used (prompt + answer), as OpenRouter reported
    created_at: datetime = Field(default_factory=utc_now, index=True)


class Alumnus(SQLModel, table=True):
    """An OB/OG (a graduate of the seminar) who agreed to be contacted for
    visits (Kenichi). Seminar-wide; members only (see routes/alumni.py)."""

    id: int | None = Field(default=None, primary_key=True)
    name: str
    year: str = ""  # their graduating year or gen, e.g. "2022" or "Gen 5"
    company: str = ""
    industry: str = ""
    email: str = ""
    phone: str = ""
    prefers: str = "either"  # "email", "phone" or "either"
    notes: str = ""
    consent: bool = False  # ticked by whoever added them: they agreed to be listed
    added_by: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AlumnusContact(SQLModel, table=True):
    """A member asking an OB/OG for a visit, logged so nobody messages them twice."""

    id: int | None = Field(default=None, primary_key=True)
    alumnus_id: int = Field(foreign_key="alumnus.id", index=True)
    member_id: int | None = Field(default=None, foreign_key="user.id")
    at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# Connecting, creating tables, and the first gens
# ---------------------------------------------------------------------------


def normalize_database_url(url: str) -> str:
    """Make sure a Postgres URL uses the psycopg (version 3) driver.

    Supabase hands out URLs starting with "postgresql://" (some hosts use
    "postgres://"). SQLAlchemy needs "postgresql+psycopg://" to know which
    driver to use.
    """
    for old_prefix in ("postgres://", "postgresql://"):
        if url.startswith(old_prefix):
            return "postgresql+psycopg://" + url[len(old_prefix):]
    return url


def make_engine(url: str):
    """Create a SQLAlchemy engine for the given database URL."""
    if url.startswith("sqlite"):
        # SQLite normally refuses to be used from more than one thread;
        # FastAPI serves requests from several threads, so we allow it.
        return create_engine(url, connect_args={"check_same_thread": False})
    # pool_pre_ping checks a connection still works before using it, which
    # avoids errors after the database has been idle for a while.
    return create_engine(url, pool_pre_ping=True)


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL") or "sqlite:///./local.db")
engine = make_engine(DATABASE_URL)

FIRST_GENS = range(1, 13)  # Gen 1 to Gen 12 exist from the very first start


def create_db_and_tables(target_engine=None) -> None:
    """Create missing tables, add missing columns, make sure Gen 1-12 exist,
    and copy over data from before v2 (once).

    This only *adds* things. Renaming, removing or changing a column needs a
    migration tool such as Alembic (see the README).
    """
    from move_from_v1 import move  # here: it imports this file

    target_engine = target_engine or engine
    SQLModel.metadata.create_all(target_engine)
    add_missing_columns(target_engine)
    enable_row_level_security(target_engine)
    with Session(target_engine) as session:
        seed_gens(session)
        move_legacy_attachments(session)
        move(session)


def seed_gens(session: Session) -> None:
    """Add Gen 1 to Gen 12 if they're missing."""
    existing = set(session.exec(select(Gen.number)).all())
    for number in FIRST_GENS:
        if number not in existing:
            session.add(Gen(number=number))
    session.commit()


def move_legacy_attachments(session: Session) -> None:
    """Move the single file of assignments, exams and submissions saved the old
    way (in their file_id column) into the Attachment table. Runs at every
    start, but only does anything once per item."""
    for model, key in ((Task, "task_id"), (Submission, "submission_id")):
        for item in session.exec(select(model).where(model.file_id.is_not(None))).all():
            if session.exec(select(Attachment).where(Attachment.file_id == item.file_id)).first() is None:
                session.add(Attachment(file_id=item.file_id, **{key: item.id}))
            item.file_id = None
            session.add(item)
    session.commit()


def enable_row_level_security(target_engine=None) -> list[str]:
    """Switch on Postgres "row level security" (RLS) for every table of the site.

    Why: Supabase also offers every table in the "public" schema through its
    own automatic web API (PostgREST). With RLS on and no rules ("policies"),
    that API can read and change nothing, so the tables are only reachable
    through this site. The site itself is unaffected: it connects as the
    tables' owner, and Postgres doesn't apply RLS to a table's owner.

    Only tables this connection owns are changed (otherwise the site could
    lock itself out); others are reported in the log. SQLite has no RLS, so
    there this does nothing. Returns the names of the tables it switched on.
    """
    target_engine = target_engine or engine
    if target_engine.dialect.name != "postgresql":
        return []
    names = [table.name for table in SQLModel.metadata.sorted_tables]
    switched_on = []
    with target_engine.begin() as connection:
        rows = connection.execute(text(
            "SELECT c.relname, c.relrowsecurity, pg_get_userbyid(c.relowner) = current_user "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
        )).all()
        for name, has_rls, owned in rows:
            if name not in names or has_rls:
                continue
            if not owned:
                print(f"Database: can't switch on row level security for {name}: this connection doesn't own it")
                continue
            connection.execute(text(f'ALTER TABLE public."{name}" ENABLE ROW LEVEL SECURITY'))
            switched_on.append(name)
    if switched_on:
        print(f"Database: switched on row level security for {len(switched_on)} tables")
    return switched_on


def _sql_literal(value) -> str | None:
    """A default value written as SQL, or None if it isn't a simple value."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return None


def add_missing_columns(target_engine=None) -> list[str]:
    """Add columns that exist in the code above but not yet in the database.

    create_all() only creates whole tables, so when a new field is added to a
    table that already exists (e.g. on the live database), its column must be
    added separately. Each new column gets the field's default value, so
    existing rows stay valid. Returns the names of the columns it added.
    """
    target_engine = target_engine or engine
    inspector = inspect(target_engine)
    statements = []
    for mapper in SQLModel._sa_registry.mappers:
        model, table = mapper.class_, mapper.local_table
        if not inspector.has_table(table.name):
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            column_type = column.type.compile(dialect=target_engine.dialect)
            sql = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}'
            field = model.model_fields.get(column.name)
            default = _sql_literal(field.default) if field is not None else None
            if default is not None:
                sql += f" DEFAULT {default}"
                if not column.nullable:
                    sql += " NOT NULL"
            statements.append((f"{table.name}.{column.name}", sql))
    if statements:
        with target_engine.begin() as connection:
            for name, sql in statements:
                connection.execute(text(sql))
                print(f"Database: added the new column {name}")
    return [name for name, _ in statements]


DATABASE_LIMIT = 500 * 1024 * 1024  # Supabase's free plan: 500 MB, then the database turns read-only


def database_size(session: Session) -> int | None:
    """How many bytes the database takes up, or None if it can't be told."""
    try:
        if session.get_bind().dialect.name == "postgresql":
            return session.exec(text("SELECT pg_database_size(current_database())")).one()[0]
        if session.get_bind().dialect.name == "sqlite":
            pages = session.exec(text("PRAGMA page_count")).one()[0]
            page_size = session.exec(text("PRAGMA page_size")).one()[0]
            return pages * page_size
    except Exception:  # noqa: BLE001 - a size we can't read just isn't shown
        return None
    return None


def get_session():
    """FastAPI dependency: gives each request its own database session."""
    with Session(engine) as session:
        yield session
