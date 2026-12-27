"""The seminar chat (Yuri's Knowledge Hub): ask about anything on the
dashboard and get an answer with links to where it is.

What it may use: everything a member can see in the classes they can open,
namely classes, assignments and exams, submissions (titles, descriptions,
text), and what members' agents produced (outputs, forecasts, monitors), plus
the OB/OG list (names, companies, industries, notes). Never: passwords, keys,
login IDs, sign-ins, or the alumni's email addresses and phone numbers (the
answer links to the OB/OG page instead). Skills and the agents themselves are
on Redang.

How it answers: it picks the items that match the question best (shared
words; for Japanese, shared pairs of characters), adds the upcoming
deadlines, and asks the AI model (OpenRouter) to answer only from those,
citing them as [1], [2]... The page shows buttons to open each cited item.

The budget: OpenRouter's daily allowance is shared by the whole seminar
(OPENROUTER_DAILY_REQUESTS a day), with a cap per member. Without an AI key, or once the budget is used up, the chat still
answers with the matching items as search results.
"""

import html
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta

import os
import requests
from markupsafe import Markup
from sqlmodel import Session, func, select

import datapoints
import forecasts
from agentwork import KINDS
from db import (AgentForecast, AgentMonitor, AgentName, AgentOutput, Alumnus, ChatMessage, Submission, Task, User, as_utc,
                utc_now)
from permissions import can_see_agent_work, can_see_submission, can_see_task, kind_switched_on, visible_courses
from security import Viewer
from web import JST, jst, relative_time

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"
MAX_SOURCES = 12  # items sent to the model with each question
SOURCE_CHARS = 1200  # at most this much of each item's text
HISTORY = 6  # earlier messages sent along, so follow-up questions work
QUESTIONS_PER_DAY = 20  # per member (Japan day)
DEFAULT_DAILY_REQUESTS = 50  # OpenRouter's free allowance; set OPENROUTER_DAILY_REQUESTS to change it
TIMEOUT = 60
SUGGESTIONS = ["Brief me on this week", "What's due in the next two weeks?",
               "What did our agents find this week?", "Who forecasts real estate, and what do they say?"]
BRIEFING = "brief me on this week"

STOP_WORDS = {"the", "and", "for", "what", "which", "who", "when", "where", "how", "are", "is", "was", "were",
              "this", "that", "with", "from", "about", "any", "our", "your", "you", "me", "my", "we", "of", "to",
              "in", "on", "it", "do", "does", "did", "can", "should", "a", "an", "be", "there", "have", "has",
              "show", "tell", "give", "find", "please", "they", "say"}


@dataclass
class Source:
    kind: str  # "Class", "Assignment", "Exam", "Submission", "Agent output", "Forecast", "OB/OG", ...
    title: str
    text: str
    url: str
    weight: float = 1.0

    def words(self) -> set[str]:
        return tokens(f"{self.kind} {self.title} {self.title} {self.text}")

    def ref(self) -> dict:
        return {"kind": self.kind, "title": self.title, "url": self.url}


def tokens(text: str) -> set[str]:
    """Lowercase words (2+ letters), plus pairs of Japanese characters."""
    text = text.lower()
    found = {w.rstrip("s") or w for w in re.findall(r"[a-z0-9][a-z0-9\-]+", text) if w not in STOP_WORDS}
    cjk = re.sub(r"[^぀-ヿ㐀-鿿]", " ", text)
    for run in cjk.split():
        found |= {run[i:i + 2] for i in range(len(run) - 1)} or {run}
    return found


def short(text: str | None, limit: int = SOURCE_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "..."


# ---------------------------------------------------------------------------
# What it knows: everything the member may see (minus private details)
# ---------------------------------------------------------------------------


SUBMISSIONS_READ = 400  # the newest ones
OUTPUTS_READ = 300


def sources_for(db: Session, viewer: Viewer) -> list[Source]:
    """One lookup per kind of thing, over all the classes at once."""
    now = utc_now()
    found: list[Source] = []
    upcoming: list[str] = []
    users = {u.id: u.full_name for u in db.exec(select(User)).all()}
    name = lambda user_id: users.get(user_id, "a former member")  # noqa: E731
    courses = {course.id: course for course in visible_courses(db, viewer)}
    label = {course.id: course.title or "a class" for course in courses.values()}
    for course in courses.values():
        found.append(Source("Class", label[course.id], f"{course.description}\nRuns {course.start_month:%B %Y} to "
                            f"{course.end_month:%B %Y}." + (f"\nDocuments folder: {course.documents_url}"
                                                            if course.documents_url else ""),
                            f"/classes/{course.id}", weight=0.6))
    for task in db.exec(select(Task).where(Task.course_id.in_(courses))).all():
        if not kind_switched_on(courses[task.course_id], task.kind) or not can_see_task(viewer, task):
            continue
        where = label[task.course_id]
        found.append(Source(task.kind.capitalize(), f"{task.title} ({where})",
                            f"Due {jst(task.due_at)} ({relative_time(task.due_at)}). {task.description or ''}\n"
                            f"{short(task.content_text)}", f"/classes/{task.course_id}/{task.kind}s"))
        if now - timedelta(days=7) <= as_utc(task.due_at) <= now + timedelta(days=14):
            upcoming.append(f"{where}: {task.kind} \"{task.title}\" due {jst(task.due_at)} ({relative_time(task.due_at)})")
    for sub in db.exec(select(Submission).where(Submission.course_id.in_(courses))
                       .order_by(Submission.created_at.desc()).limit(SUBMISSIONS_READ)).all():
        if kind_switched_on(courses[sub.course_id], sub.kind) and can_see_submission(viewer, sub):
            found.append(Source("Submission", f"\"{sub.title or 'Untitled'}\" by {name(sub.student_id)} ({label[sub.course_id]})",
                                f"{sub.kind.capitalize()} submission, {jst(sub.created_at)}. {sub.description or ''}\n"
                                f"{short(sub.content_text, 600)}",
                                f"/classes/{sub.course_id}/{sub.kind}s/students/{sub.student_id}", weight=0.8))
    found.append(Source("Deadlines", "Deadlines from a week ago to two weeks ahead",
                        "Today is " + now.astimezone(JST).strftime("%A %Y-%m-%d") + ".\n"
                        + ("\n".join(upcoming) or "No deadlines in that time."), "/classes", weight=3.0))

    open_to = [course.id for course in courses.values() if can_see_agent_work(db, viewer, course)]
    this_week = []
    for output, agent in db.exec(select(AgentOutput, AgentName).join(AgentName, AgentName.id == AgentOutput.agent_id)
                                 .where(AgentOutput.course_id.in_(open_to))
                                 .order_by(AgentOutput.created_at.desc()).limit(OUTPUTS_READ)).all():
        kind = KINDS[output.kind][0]
        found.append(Source("Agent output", f"{output.title} by {name(output.owner_id)}",
                            f"{kind} from the agent {agent.name}, {jst(output.created_at)}, {label[output.course_id]}.\n"
                            f"{short(output.content_text, 800)}", f"/agent-outputs/{output.id}"))
        if as_utc(output.created_at) >= now - timedelta(days=7):
            this_week.append(f"{jst(output.created_at)} {kind}: {output.title} by {name(output.owner_id)}")
    found.append(Source("This week's agent outputs", "What agents made in the last 7 days",
                        "\n".join(this_week[:40]) or "Nothing new.", "/classes", weight=1.2))
    for monitor in db.exec(select(AgentMonitor).where(AgentMonitor.course_id.in_(open_to))).all():
        found.append(Source("Monitor", f"{monitor.name} by {name(monitor.owner_id)}",
                            f"{short(monitor.value, 300)} (updated {jst(monitor.updated_at)})",
                            f"/classes/{monitor.course_id}/people/{monitor.owner_id}?show=monitors", weight=0.8))
    latest: dict[tuple, AgentForecast] = {}
    earlier: dict[tuple, AgentForecast] = {}
    for sent, _ in forecasts.load(db, open_to):
        key = (sent.course_id, sent.owner_id, forecasts.company_key(sent))
        if key not in latest:
            latest[key] = sent
        elif key not in earlier and sent.week != latest[key].week:
            earlier[key] = sent
    said = lambda f: forecasts.number(f.value if f.value is not None else f.decision)  # noqa: E731
    for key, sent in latest.items():
        data = ", ".join(datapoints.LABELS[k] for k in (sent.data_points or {}) if k in datapoints.LABELS)
        found.append(Source("Forecast", f"{sent.company} by {name(sent.owner_id)}",
                            f"Week {sent.week}: {said(sent)} {sent.unit} {sent.view}"
                            + (f"; before that {said(earlier[key])}" if key in earlier else "")
                            + f". {short(sent.reason, 500)}" + (f" Based on: {data}." if data else ""),
                            forecasts.forecast_url(sent)))
    if viewer.is_member:  # OB/OG: names and where they work, never their email or phone
        for alum in db.exec(select(Alumnus)).all():
            found.append(Source("OB/OG", alum.name, f"Graduated {alum.year or '?'}; {alum.company or '?'} "
                                f"({alum.industry or '?'}). {alum.notes}", "/alumni"))
    return found


def best_sources(question: str, sources: list[Source]) -> list[Source]:
    """The items that share the most words with the question (deadlines always)."""
    wanted = tokens(question)
    briefing = BRIEFING in question.lower()

    def score(source: Source) -> float:
        if briefing and source.kind in ("Deadlines", "This week's agent outputs"):
            return 100 * source.weight
        return len(wanted & source.words()) * source.weight

    ranked = sorted(sources, key=score, reverse=True)
    picked = [s for s in ranked if score(s) > 0][:MAX_SOURCES]
    deadlines = next((s for s in sources if s.kind == "Deadlines"), None)
    if deadlines and deadlines not in picked:
        picked = picked[:MAX_SOURCES - 1] + [deadlines]
    return picked


# ---------------------------------------------------------------------------
# The shared daily budget
# ---------------------------------------------------------------------------


def ai_key() -> str:
    return (os.getenv("OPENROUTER_API_KEY") or "").strip()


def model_name() -> str:
    return (os.getenv("OPENROUTER_MODEL") or DEFAULT_MODEL).strip()


def daily_requests() -> int:
    try:
        return max(1, int(os.getenv("OPENROUTER_DAILY_REQUESTS") or DEFAULT_DAILY_REQUESTS))
    except ValueError:
        return DEFAULT_DAILY_REQUESTS


def today_start():
    return utc_now().astimezone(JST).replace(hour=0, minute=0, second=0, microsecond=0)


_key_cache: dict = {"at": 0.0, "data": None}
_key_lock = threading.Lock()


def key_info() -> dict | None:
    """OpenRouter's own figures for the key (credit used and left), cached for
    10 minutes; None if there's no key or it can't be read."""
    if not ai_key():
        return None
    with _key_lock:
        if time.time() - _key_cache["at"] < 600:
            return _key_cache["data"]
        data = None
        try:
            response = requests.get("https://openrouter.ai/api/v1/key", timeout=10,
                                    headers={"Authorization": f"Bearer {ai_key()}"})
            if response.ok:
                data = response.json().get("data")
        except (requests.RequestException, ValueError):
            data = None
        _key_cache.update(at=time.time(), data=data)
        return data


def budget(db: Session, viewer: Viewer | None = None) -> dict:
    """Today's (Japan time) OpenRouter requests for the whole seminar:
    what's
    used and what's left."""
    start = today_start()
    total = daily_requests()
    chat_used = db.exec(select(func.count(ChatMessage.id)).where(ChatMessage.used_ai.is_(True),
                                                                 ChatMessage.created_at >= start)).one()
    tokens_today = db.exec(select(func.coalesce(func.sum(ChatMessage.tokens), 0))
                           .where(ChatMessage.created_at >= start)).one()
    mine = 0
    if viewer is not None:
        mine = db.exec(select(func.count(ChatMessage.id)).where(
            ChatMessage.user_id == viewer.id, ChatMessage.role == "user", ChatMessage.created_at >= start)).one()
    return {"total": total, "chat_used": chat_used, "chat_left": max(0, total - chat_used),
            "tokens_today": tokens_today, "mine_left": max(0, QUESTIONS_PER_DAY - mine),
            "per_member": QUESTIONS_PER_DAY, "has_key": bool(ai_key()), "key": key_info()}


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------

_ask_lock = threading.Lock()


def prompt_for(question: str, sources: list[Source], history: list[ChatMessage]) -> list[dict]:
    listing = "\n\n".join(f"[{n}] {s.kind}: {s.title}\n{s.text}" for n, s in enumerate(sources, 1))
    system = ("You are the chat assistant of a university research seminar's dashboard (the Fukuhara Research "
              "Seminar). Answer members' questions using ONLY the numbered sources in the latest message and the "
              "conversation so far. Cite each fact with its source number in square brackets, like [2]; the page "
              "turns citations into buttons that open that item, so cite the item a member should open when they "
              "ask where something is. If the sources don't contain the answer, say so plainly and suggest where on "
              "the dashboard to look. Never invent contact details: for OB/OG contacts, point to the OB/OG page. "
              "Be brief (at most about 8 short lines or bullet points) and answer in the language of the question.")
    messages = [{"role": "system", "content": system}]
    for message in history[-HISTORY:]:
        messages.append({"role": message.role, "content": message.content[:2000]})
    messages.append({"role": "user", "content": f"SOURCES\n{listing}\n\nQUESTION\n{question}"})
    return messages


def linked(text: str, sources: list[dict]) -> Markup:
    """An answer as safe HTML: escaped, with [n] linking to source n."""
    escaped = html.escape(text.strip())

    def cite(match: re.Match) -> str:
        n = int(match.group(1))
        if 1 <= n <= len(sources):
            return f'<a href="{html.escape(sources[n - 1]["url"])}" class="ask-cite">[{n}]</a>'
        return match.group(0)

    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)  # the model's **bold**
    return Markup(re.sub(r"\[(\d{1,2})\]", cite, escaped))


def cited(text: str, sources: list[dict]) -> list[tuple[int, dict]]:
    """The sources an answer cites, in order (all of them if it cites none)."""
    numbers = []
    for match in re.finditer(r"\[(\d{1,2})\]", text or ""):
        n = int(match.group(1))
        if 1 <= n <= len(sources) and n not in numbers:
            numbers.append(n)
    return [(n, sources[n - 1]) for n in numbers] if numbers else list(enumerate(sources, 1))[:6]


def ask(db: Session, viewer: Viewer, question: str) -> ChatMessage:
    """Answer one question (saving both messages) and return the answer."""
    question = " ".join(question.split())[:1000]
    history = list(db.exec(select(ChatMessage).where(ChatMessage.user_id == viewer.id)
                           .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(HISTORY)).all())[::-1]
    earlier = " ".join(m.content for m in history if m.role == "user")[-300:]
    sources = best_sources(f"{question} {earlier}", sources_for(db, viewer))
    refs = [s.ref() for s in sources]
    db.add(ChatMessage(user_id=viewer.id, role="user", content=question))
    db.commit()
    answer = ChatMessage(user_id=viewer.id, role="assistant", content="", sources=refs)
    with _ask_lock:
        left = budget(db, viewer)
        if not left["has_key"]:
            answer.note = "No AI model is set up (OPENROUTER_API_KEY), so here's what matches on the dashboard."
        elif left["mine_left"] <= 0:
            answer.note = f"You've asked {QUESTIONS_PER_DAY} questions today, the most per member; here's what matches."
        elif left["chat_left"] <= 0:
            answer.note = "The seminar's AI budget for chat is used up today; here's what matches on the dashboard."
        else:
            answer.used_ai = True
            db.add(answer)
            db.commit()  # counts against the budget straight away
    if answer.used_ai:
        try:
            response = requests.post(
                OPENROUTER_URL,
                headers={"Authorization": f"Bearer {ai_key()}", "Content-Type": "application/json",
                         "X-Title": "Fukuhara Research Seminar Dashboard"},
                json={"model": model_name(), "temperature": 0.2,
                      "messages": prompt_for(question, sources, history)},
                timeout=TIMEOUT)
            response.raise_for_status()
            data = response.json()
            answer.content = data["choices"][0]["message"]["content"] or ""
            answer.tokens = int((data.get("usage") or {}).get("total_tokens") or 0)
        except (requests.RequestException, KeyError, IndexError, ValueError, TypeError):
            answer.note = "The AI model didn't answer just now; here's what matches on the dashboard."
    db.add(answer)
    db.commit()
    db.refresh(answer)
    return answer
