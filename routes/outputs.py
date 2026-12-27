"""What members' AI agents produced: each member's page in a class, one
output, one forecast, and the member's own forms (add, delete, mark a monitor,
an agent's settings, links to other places, the upload key).

Members see everyone's; only the member themself changes theirs (an admin can
delete an output, a forecast or a monitor). Guests don't see these pages.
"""

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlmodel import Session, func, select

import agentwork
import charts
import datapoints
import forecasts
from agentwork import KINDS, Refused, clean_link
from db import (AgentForecast, AgentMonitor, AgentName, AgentOutput, Attachment, Course, DashboardLink, Gen, StoredFile,
                User, get_session)
from permissions import can_change_agent_work, can_delete_agent_work, can_see_agent_work, student_is_enrolled
from routes.common import get_course, not_found
from security import (KeyEncryptionNotConfigured, Viewer, checked_member, cookie_is_secure, decrypt_api_key, forbidden,
                      new_upload_key, require_member)
from uploads import MAX_FILES_PER_ITEM, UploadRefused, chosen_files
from web import BASE_DIR, clean_text, form_error, hx_redirect, jst, render

router = APIRouter()

OUTPUTS_LISTED = 100  # the newest on a person's page; a link there lists them all
LINK_KINDS = {"site": "Site", "artifact": "Artifact", "market": "Market profile", "repo": "Repo", "document": "Document"}
LINK_ACCESS = {"public": "Public", "keio": "Keio login", "owner": "Owner only"}
MAX_LINKS = 30  # per member and class
SHOWS = ("all", "forecast", "monitors", "outputs", "composition")


def person_url(course_id: int, user_id: int, show: str = "") -> str:
    return f"/classes/{course_id}/people/{user_id}" + (f"?show={show}" if show else "")


# ---------------------------------------------------------------------------
# A member's page
# ---------------------------------------------------------------------------


def visible_course(db: Session, viewer: Viewer, course_id: int) -> Course:
    """The class, if this viewer may see its agents' work (404 otherwise)."""
    course = get_course(db, viewer, course_id)
    if not can_see_agent_work(db, viewer, course):
        raise not_found()
    return course


@router.get("/classes/{course_id}/people/{user_id}")
def person_page(request: Request, course_id: int, user_id: int, show: str = "all", older: bool = False,
                viewer: Viewer = Depends(require_member), db: Session = Depends(get_session)):
    course = visible_course(db, viewer, course_id)
    found = db.exec(select(User, Gen).join(Gen, Gen.id == User.gen_id, isouter=True)
                    .where(User.id == user_id, User.role == "student")).first()
    if found is None:
        raise not_found("Member not found")
    person, gen = found
    mine = lambda model: (model.owner_id == person.id, model.course_id == course.id)  # noqa: E731
    outputs = agentwork.output_lines(db, *mine(AgentOutput))
    loaded = forecasts.load(db, course.id, person.id)
    monitors = db.exec(select(AgentMonitor, StoredFile).join(StoredFile, StoredFile.id == AgentMonitor.file_id, isouter=True)
                       .where(*mine(AgentMonitor))
                       .order_by(AgentMonitor.position.is_(None), AgentMonitor.position, AgentMonitor.is_forecast.desc(),
                                 AgentMonitor.updated_at.desc())).all()
    links = db.exec(select(DashboardLink).where(*mine(DashboardLink)).order_by(DashboardLink.created_at)).all()
    if not (outputs or loaded or monitors or links) and not student_is_enrolled(db, person, course):
        raise not_found("Member not found")
    rows = forecasts.rows(db, loaded)
    own = viewer.id == person.id
    listed = outputs if older else outputs[:OUTPUTS_LISTED]
    composition = agentwork.composition(outputs, [forecast for forecast, _ in loaded])
    return render(
        request, db, viewer, "person.html", course=course, person=person, gen=gen, own=own,
        can_add=own and student_is_enrolled(db, person, course), outputs=outputs, listed=listed,
        rows=rows,
        monitors=[pair for pair in monitors if not pair[0].hidden],
        hidden_monitors=[pair for pair in monitors if pair[0].hidden and own], links=links, composition=composition, weeks=forecasts.last_weeks(forecasts.MAX_WEEKS),
        show=show if show in SHOWS else "all", kinds_used=[k for k in KINDS if any(o["kind"] == k for o in listed)],
        link_kinds=LINK_KINDS, link_access=LINK_ACCESS,
        jump_url=next((p["url"] for p in composition["agents"] if p["url"]), None),
        linked_agents=sum(bool(p["url"]) for p in composition["agents"]))


@router.get("/classes/{course_id}/agents/{user_id}")
def old_person_address(course_id: int, user_id: int):
    """Where a student's agent dashboard was before v2."""
    return RedirectResponse(person_url(course_id, user_id), status_code=301)


# ---------------------------------------------------------------------------
# One output, one forecast
# ---------------------------------------------------------------------------


def get_item(db: Session, viewer: Viewer, model, item_id: int):
    """An output, forecast, monitor or link this viewer may see, with its class (404 otherwise)."""
    item = db.get(model, item_id)
    if item is None:
        raise not_found()
    return item, visible_course(db, viewer, item.course_id)


@router.get("/agent-outputs/{output_id}")
def output_page(request: Request, output_id: int, viewer: Viewer = Depends(require_member),
                db: Session = Depends(get_session)):
    output, course = get_item(db, viewer, AgentOutput, output_id)
    person, agent, files = db.get(User, output.owner_id), db.get(AgentName, output.agent_id), files_of(db, output)
    return render(request, db, viewer, "agent_output.html", course=course, output=output, person=person, agent=agent,
                  files=files, can_delete=can_delete_agent_work(viewer, output), own=viewer.id == person.id,
                  whole_link=clean_link(output.content_text))


def files_of(db: Session, output: AgentOutput) -> list[StoredFile]:
    return db.exec(select(StoredFile).join(Attachment, Attachment.file_id == StoredFile.id)
                   .where(Attachment.output_id == output.id).order_by(Attachment.position)).all()


def look(request: Request, db: Session, viewer: Viewer, item: AgentOutput | AgentMonitor, title: str, when,
         text: str | None, files: list[StoredFile], file: int = 0, full: str | None = None):
    """The popup that shows an output or a monitor over the page. `file`: which of its files to start with."""
    views = [{"name": "Text", "text": text, "link": clean_link(text)}] if text else []
    views += [{"name": stored.filename, "file": stored} for stored in files]
    person, agent = db.get(User, item.owner_id), db.get(AgentName, item.agent_id)
    return render(request, db, viewer, "partials/look.html", title=title, views=views, full=full,
                  about=f"{person.full_name} \u00b7 Agent: {agent.name} \u00b7 {jst(when)}",
                  at=next((n for n, view in enumerate(views) if file and view.get("file") and view["file"].id == file), 0))


@router.get("/agent-outputs/{output_id}/popup")
def output_popup(request: Request, output_id: int, file: int = 0, viewer: Viewer = Depends(require_member),
                 db: Session = Depends(get_session)):
    output, _ = get_item(db, viewer, AgentOutput, output_id)
    return look(request, db, viewer, output, output.title, output.created_at, output.content_text, files_of(db, output),
                file, full=f"/agent-outputs/{output.id}")


@router.get("/monitors/{monitor_id}/popup")
def monitor_popup(request: Request, monitor_id: int, viewer: Viewer = Depends(require_member),
                  db: Session = Depends(get_session)):
    monitor, _ = get_item(db, viewer, AgentMonitor, monitor_id)
    if monitor.hidden and viewer.id != monitor.owner_id:
        raise not_found()
    stored = db.get(StoredFile, monitor.file_id) if monitor.file_id else None
    return look(request, db, viewer, monitor, monitor.name, monitor.updated_at, None if stored else monitor.value,
                [stored] if stored else [])


@router.get("/forecasts/{forecast_id}")
def forecast_page(request: Request, forecast_id: int, viewer: Viewer = Depends(require_member),
                  db: Session = Depends(get_session)):
    """One member's forecast of one company: this week, week by week, its data and evidence."""
    forecast, course = get_item(db, viewer, AgentForecast, forecast_id)
    return company_page(request, db, viewer, course, forecast)


@router.get("/monitors/{monitor_id}/forecast")
def monitor_forecast_page(request: Request, monitor_id: int, viewer: Viewer = Depends(require_member),
                          db: Session = Depends(get_session)):
    """The same page, for a monitor marked as the forecast."""
    monitor, course = get_item(db, viewer, AgentMonitor, monitor_id)
    if not monitor.is_forecast or not monitor.company:
        return RedirectResponse(person_url(course.id, monitor.owner_id, "monitors"), status_code=303)
    return company_page(request, db, viewer, course, monitor)


def company_page(request: Request, db: Session, viewer: Viewer, course: Course, item: AgentForecast | AgentMonitor):
    key = forecasts.company_key(item)
    loaded = [(f, a) for f, a in forecasts.load(db, course.id, item.owner_id) if forecasts.company_key(f) == key]
    if not loaded:
        raise not_found()
    rows = forecasts.rows(db, loaded)
    by_week: dict[str, AgentForecast] = {}
    for sent, _ in loaded:
        by_week.setdefault(sent.week, sent)
    debates = agentwork.output_lines(db, AgentOutput.owner_id == item.owner_id, AgentOutput.course_id == course.id,
                                     AgentOutput.kind == "debate", limit=5)
    return render(request, db, viewer, "forecast.html", course=course, person=db.get(User, item.owner_id),
                  row=rows[0] if rows else None, latest=loaded[0][0], agent=loaded[0][1],
                  sent=sorted(by_week.values(), key=lambda f: f.week, reverse=True), debates=debates,
                  can_delete=can_delete_agent_work(viewer, item), own=viewer.id == item.owner_id)


# ---------------------------------------------------------------------------
# Adding an output, a forecast or a monitor on your own page
# ---------------------------------------------------------------------------


def own_course(db: Session, viewer: Viewer, course_id: int) -> Course:
    course = visible_course(db, viewer, course_id)
    if not viewer.is_student or not student_is_enrolled(db, viewer.user, course):
        raise forbidden("Only students in this class can add their agents' work.")
    return course


def site_address(request: Request) -> str:
    """The site's address as agents should use it (Render passes requests on as http)."""
    return f"{'https' if cookie_is_secure(request) else request.url.scheme}://{request.url.netloc}"


def connector_prompt(request: Request, course: Course) -> str:
    """The connector as instructions for any AI agent, filled in for this class (never with the key)."""
    text = (BASE_DIR / "connector" / "dashboard_connector_prompt.md").read_text("utf-8")
    return text.replace("[DASHBOARD_URL]", site_address(request)).replace("[DASHBOARD_CLASS]", str(course.id))


def add_form(request: Request, db: Session, viewer: Viewer, course: Course, pick: str, values: dict | None = None,
             error: str | None = None):
    agents = db.exec(select(AgentName).where(AgentName.owner_id == viewer.id, AgentName.course_id == course.id)
                     .order_by(func.lower(AgentName.name))).all()
    monitors = db.exec(select(AgentMonitor.name).where(AgentMonitor.owner_id == viewer.id,
                                                       AgentMonitor.course_id == course.id)
                       .order_by(func.lower(AgentMonitor.name))).all()
    return render(request, db, viewer, "partials/add_agent_output.html", status_code=400 if error else 200,
                  course=course, agents=agents, monitors=monitors, pick=pick,
                  companies=forecasts.companies(forecasts.load(db, course.id, viewer.id)), values=values or {}, error=error,
                  weeks=forecasts.last_weeks(4)[::-1], has_key=bool(viewer.user.upload_key_hash),
                  site=site_address(request), prompt=connector_prompt(request, course), max_files=MAX_FILES_PER_ITEM)


@router.get("/classes/{course_id}/agent-outputs/new")
def add_agent_output_form(request: Request, course_id: int, pick: str = "output",
                          viewer: Viewer = Depends(require_member), db: Session = Depends(get_session)):
    pick = pick if pick in ("output", "forecast", "monitor") else "output"
    return add_form(request, db, viewer, own_course(db, viewer, course_id), pick)


@router.post("/classes/{course_id}/agent-outputs")
def add_agent_output(
    request: Request, course_id: int, pick: str = Form("output"), agent: str = Form(""), new_agent: str = Form(""),
    redang: str = Form(""), kind: str = Form("report"), title: str = Form(""), text: str = Form(""),
    files: list[UploadFile] | None = File(None), points: str = Form(""), company: str = Form(""), price: str = Form(""),
    unit: str = Form("JPY"), stock: str = Form(""), view: str = Form(""), week: str = Form(""), reason: str = Form(""),
    monitor: str = Form(""), new_monitor: str = Form(""), value: str = Form(""), is_forecast: bool = Form(False),
    forecast_of: str = Form(""), forecast_company: str = Form(""), forecast_stock: str = Form(""),
    viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session),
):
    """The "Add it yourself" form: the same as what an agent sends itself."""
    course = own_course(db, viewer, course_id)
    typed = {key: item for key, item in locals().items() if isinstance(item, (str, bool))}
    try:
        name = new_agent if agent in ("", "new") else agent
        maker = agentwork.named_agent(db, viewer.id, course.id, name)
        maker.redang_url = agentwork.clean_redang(redang) or maker.redang_url
        if pick == "forecast":
            agentwork.add_forecast(db, maker, company, price, stock=stock, unit=unit, view=view, week=week,
                                   reason=reason, data_points=datapoints.from_lines(points))
        elif pick == "monitor":
            of = picked_company(db, viewer, course.id, forecast_of, forecast_company, forecast_stock) if is_forecast else ()
            agentwork.set_monitor(db, maker, new_monitor if monitor in ("", "new") else monitor, value, None,
                                  is_forecast or None, *of)  # not ticked: a mark it has stays
        else:
            body, problem = clean_text(text, agentwork.MAX_TEXT)
            if problem:
                raise Refused(problem)
            agentwork.add_output(db, maker, kind, title, body, chosen_files(files), datapoints.from_lines(points))
    except (Refused, UploadRefused) as refusal:
        db.rollback()
        return add_form(request, db, viewer, course, pick, typed, str(refusal))
    db.commit()
    return hx_redirect(person_url(course.id, viewer.id))


def deletable(db: Session, viewer: Viewer, model, item_id: int):
    item, _ = get_item(db, viewer, model, item_id)
    if not can_delete_agent_work(viewer, item):
        raise forbidden("Only the member whose agent made this (or an admin) can delete it.")
    return item


@router.post("/agent-outputs/{output_id}/delete")
def remove_output(output_id: int, viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    output = deletable(db, viewer, AgentOutput, output_id)
    back = person_url(output.course_id, output.owner_id)
    agentwork.delete_output(db, output)
    db.commit()
    return hx_redirect(back)


@router.post("/forecasts/{forecast_id}/delete")
def remove_forecast(forecast_id: int, viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    forecast = deletable(db, viewer, AgentForecast, forecast_id)
    back = person_url(forecast.course_id, forecast.owner_id)
    db.delete(forecast)
    db.commit()
    return hx_redirect(back)


@router.post("/monitors/{monitor_id}/delete")
def remove_monitor(monitor_id: int, viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    monitor = deletable(db, viewer, AgentMonitor, monitor_id)
    back = person_url(monitor.course_id, monitor.owner_id, "monitors")
    agentwork.delete_monitor(db, monitor)
    db.commit()
    return hx_redirect(back)


@router.post("/classes/{course_id}/monitors/arrange", status_code=204)
def arrange_monitors(course_id: int, shown: list[int] = Form([]), hidden: list[int] = Form([]),
                     viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)) -> None:
    """The order of your own monitors, and the ones you hid (static/ui.js sends all of them each time)."""
    course = visible_course(db, viewer, course_id)
    agentwork.arrange_monitors(db, viewer.id, course.id, shown, hidden)
    db.commit()


def own_monitor(db: Session, viewer: Viewer, monitor_id: int) -> AgentMonitor:
    monitor, _ = get_item(db, viewer, AgentMonitor, monitor_id)
    if not can_change_agent_work(viewer, monitor):
        raise forbidden("Only the member whose monitor it is can mark it.")
    return monitor


def picked_company(db: Session, viewer: Viewer, course_id: int, of: str, company: str, stock: str) -> tuple[str, str | None]:
    """The company chosen in partials/forecast_of.html: one of the member's own, or a new one."""
    for known in forecasts.companies(forecasts.load(db, course_id, viewer.id)):
        if of == forecasts.company_key(known):
            return known.company, known.stock
    return agentwork.needed(company, "The company", 120), stock


@router.get("/monitors/{monitor_id}/mark")
def mark_monitor_form(request: Request, monitor_id: int, viewer: Viewer = Depends(require_member),
                      db: Session = Depends(get_session)):
    return mark_popup(request, db, viewer, own_monitor(db, viewer, monitor_id))


def mark_popup(request: Request, db: Session, viewer: Viewer, monitor: AgentMonitor, values: dict | None = None,
               error: str | None = None):
    companies = forecasts.companies(forecasts.load(db, monitor.course_id, monitor.owner_id))
    keys = [forecasts.company_key(known) for known in companies]
    before = db.exec(select(AgentMonitor.name).where(
        AgentMonitor.owner_id == monitor.owner_id, AgentMonitor.course_id == monitor.course_id,
        AgentMonitor.is_forecast, AgentMonitor.id != monitor.id)).first()
    shown = [week for week in forecasts.last_weeks(forecasts.MAX_WEEKS) if week in (monitor.history or {})]
    named = [forecasts.company_key(known) for known in companies if known.company.casefold() in monitor.name.casefold()]
    of = (values or {}).get("forecast_of") or (forecasts.company_key(monitor) if monitor.company else (named or [""])[0])
    return render(request, db, viewer, "partials/mark_forecast.html", status_code=400 if error else 200, monitor=monitor,
                  companies=companies, of=of if of in keys or values else (keys + ["new"])[0], before=before, error=error,
                  values=values or {}, saved=[int(week[-2:]) for week in shown])


@router.post("/monitors/{monitor_id}/mark")
def mark_monitor(request: Request, monitor_id: int, forecast_of: str = Form(""), forecast_company: str = Form(""),
                 forecast_stock: str = Form(""), viewer: Viewer = Depends(checked_member),
                 db: Session = Depends(get_session)):
    """ "This monitor is my forecast": its history is now the graph of that company."""
    monitor = own_monitor(db, viewer, monitor_id)
    try:
        agentwork.mark_forecast(db, monitor, *picked_company(db, viewer, monitor.course_id, forecast_of, forecast_company,
                                                             forecast_stock))
    except Refused as refusal:
        db.rollback()
        return mark_popup(request, db, viewer, own_monitor(db, viewer, monitor_id), {
            "forecast_of": forecast_of or "new", "forecast_company": forecast_company, "forecast_stock": forecast_stock},
            str(refusal))
    db.commit()
    return hx_redirect(person_url(monitor.course_id, monitor.owner_id))


@router.post("/monitors/{monitor_id}/unmark")
def unmark_monitor(monitor_id: int, viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    """The graph shows the forecasts the agents sent again; the monitor keeps its history."""
    monitor = own_monitor(db, viewer, monitor_id)
    monitor.is_forecast = False
    db.add(monitor)
    db.commit()
    return hx_redirect(person_url(monitor.course_id, monitor.owner_id))


# ---------------------------------------------------------------------------
# An agent: about it, or (your own) its settings
# ---------------------------------------------------------------------------


@router.get("/agents/{agent_id}/about")
def about_agent(request: Request, agent_id: int, viewer: Viewer = Depends(require_member),
                db: Session = Depends(get_session)):
    return agent_popup(request, db, viewer, agent_id)


def agent_popup(request: Request, db: Session, viewer: Viewer, agent_id: int, error: str | None = None):
    agent, course = get_item(db, viewer, AgentName, agent_id)
    everything = agentwork.output_lines(db, AgentOutput.owner_id == agent.owner_id, AgentOutput.course_id == course.id)
    mine = [output for output in everything if output["agent"].id == agent.id]
    loaded = [forecast for forecast, maker in forecasts.load(db, course.id, agent.owner_id) if maker.id == agent.id]
    data = datapoints.total_up([o["data_points"] for o in mine] + [f.data_points for f in loaded])
    others = db.exec(select(AgentName).where(AgentName.owner_id == agent.owner_id, AgentName.course_id == course.id,
                                             AgentName.id != agent.id).order_by(func.lower(AgentName.name))).all()
    companies = {forecasts.company_key(f): f for f in reversed(loaded)}
    return render(
        request, db, viewer, "partials/agent_about.html", status_code=400 if error else 200, agent=agent, course=course,
        person=db.get(User, agent.owner_id), own=can_change_agent_work(viewer, agent), others=others, error=error,
        colour=next((p["colour"] for p in agentwork.agent_parts(everything) if p["agent"].id == agent.id),
                    charts.REST_COLOUR),
        kinds=agentwork.kinds_in_words(mine), first=mine[-1] if mine else None, last=mine[0] if mine else None,
        most=[datapoints.LABELS[key] for key in sorted(data, key=data.get, reverse=True)[:2]],
        companies=list(companies.values()))


@router.post("/agents/{agent_id}/settings")
def agent_settings(request: Request, agent_id: int, name: str = Form(""), redang: str = Form(""), join: str = Form(""),
                   viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    agent, course = get_item(db, viewer, AgentName, agent_id)
    if not can_change_agent_work(viewer, agent):
        raise forbidden("Only the member whose agent it is can change it.")
    back = person_url(course.id, agent.owner_id)
    if join.isdigit():
        kept = db.get(AgentName, int(join))
        if kept is None or kept.id == agent.id or (kept.owner_id, kept.course_id) != (agent.owner_id, agent.course_id):
            raise not_found("Agent not found")
        agentwork.join_agents(db, agent, kept)
        db.commit()
        return hx_redirect(back)
    try:
        name = agentwork.needed(name, "The agent's name", agentwork.MAX_AGENT_NAME)
        taken = db.exec(select(AgentName).where(
            AgentName.owner_id == agent.owner_id, AgentName.course_id == course.id, AgentName.id != agent.id,
            func.lower(AgentName.name) == name.lower())).first()
        if taken:
            raise Refused("You already have an agent of that name. If it's the same agent, join them below.")
        agent.name, agent.redang_url = name, agentwork.clean_redang(redang)
    except Refused as refusal:
        db.rollback()
        return agent_popup(request, db, viewer, agent_id, str(refusal))
    db.add(agent)
    db.commit()
    return hx_redirect(back)


# ---------------------------------------------------------------------------
# Linked dashboards
# ---------------------------------------------------------------------------


@router.post("/classes/{course_id}/links")
def add_link(course_id: int, url: str = Form(""), kind: str = Form("site"), label: str = Form(""),
             access: str = Form("public"), viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    course = own_course(db, viewer, course_id)
    address = clean_link(url)
    label = " ".join(label.split())
    if address is None:
        return form_error("Enter a web address starting with http:// or https://.")
    if kind not in LINK_KINDS or access not in LINK_ACCESS:
        return form_error("Choose what it is and who can open it.")
    if len(label) > 120:
        return form_error("The label can be at most 120 characters.")
    kept = db.exec(select(func.count(DashboardLink.id)).where(DashboardLink.owner_id == viewer.id,
                                                              DashboardLink.course_id == course.id)).one()
    if kept >= MAX_LINKS:
        return form_error(f"You can have at most {MAX_LINKS} links in a class. Delete one you no longer need.")
    db.add(DashboardLink(owner_id=viewer.id, course_id=course.id, url=address, kind=kind, label=label or address,
                         access=access))
    db.commit()
    return hx_redirect(person_url(course.id, viewer.id))


@router.post("/links/{link_id}/delete")
def delete_link(link_id: int, viewer: Viewer = Depends(checked_member), db: Session = Depends(get_session)):
    link, _ = get_item(db, viewer, DashboardLink, link_id)
    if not can_change_agent_work(viewer, link):
        raise forbidden("Only the member who added this link can delete it.")
    back = person_url(link.course_id, link.owner_id)
    db.delete(link)
    db.commit()
    return hx_redirect(back)


# ---------------------------------------------------------------------------
# The upload key, and the file agents send with
# ---------------------------------------------------------------------------


@router.post("/account/upload-key")
def upload_key(request: Request, replace: bool = Form(False), viewer: Viewer = Depends(checked_member),
               db: Session = Depends(get_session)):
    """Show your upload key (making it the first time), or replace it."""
    if not viewer.is_student:
        raise forbidden("Only students have an upload key.")
    user = viewer.user
    try:
        key = decrypt_api_key(user.upload_key_encrypted) if user.upload_key_encrypted and not replace else None
        if key is None and user.upload_key_hash and not replace:
            return form_error("Your key can't be shown any more. Replace it to get a new one.")
        if key is None:
            key = new_upload_key(user)
            db.add(user)
            db.commit()
    except KeyEncryptionNotConfigured:
        return form_error("Upload keys can't be made: the site's KEY_ENCRYPTION_SECRET isn't set. Please tell an admin.")
    return render(request, db, viewer, "partials/upload_key.html", key=key, replaced=replace)


@router.get("/dashboard_connector.py")
def connector(viewer: Viewer = Depends(require_member)):
    """The file agents use to send their work."""
    return PlainTextResponse((BASE_DIR / "connector" / "dashboard_connector.py").read_text("utf-8"), headers={
        "Content-Disposition": "attachment; filename=dashboard_connector.py"}, media_type="text/x-python")


@router.get("/classes/{course_id}/dashboard_connector_prompt.md")
def connector_prompt_file(request: Request, course_id: int, viewer: Viewer = Depends(require_member),
                          db: Session = Depends(get_session)):
    """The same as a prompt, for agents that don't run Python."""
    return PlainTextResponse(connector_prompt(request, own_course(db, viewer, course_id)), headers={
        "Content-Disposition": "attachment; filename=dashboard_connector_prompt.md"}, media_type="text/markdown")
