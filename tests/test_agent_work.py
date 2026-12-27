"""What AI agents produced: members' pages, the add form, the upload API and
connector, monitors, agent settings, links, and the older connector's keys."""

import re
import shlex
from datetime import timedelta

import pytest
from sqlmodel import Session, select

import forecasts
from conftest import send
from db import AgentForecast, AgentMonitor, AgentName, AgentOutput, DashboardLink, StoredFile, User, utc_now
from security import token_hash


@pytest.fixture
def course(create_class):
    return create_class(title="Equity Research", enrolled_gens=[9])


@pytest.fixture
def taro(make_person):
    return make_person("student", "taro", "Yamada Taro", gen=9)


@pytest.fixture
def hanako(make_person):
    return make_person("student", "hanako", "Sato Hanako", gen=9)


@pytest.fixture
def key(taro, upload_key):
    return upload_key(taro)


def every(engine, model):
    with Session(engine) as db:
        return db.exec(select(model)).all()


def page_of(viewer, course, person, query=""):
    return viewer.get(f"/classes/{course}/people/{person.id}{query}").text


def monitor(client, key, name="Fair value", value="1,240 JPY", agent="Earnings reader", **more):
    return client.put("/api/v2/monitors", data={"name": name, "value": value, "agent": agent} | more, headers=key)


# --- The upload key -----------------------------------------------------------------


def test_one_key_per_member_shown_again_and_replaced(client, taro, admin, course):
    find = lambda page: re.search(r"[0-9a-f]{64}", page.text).group(0)  # noqa: E731
    first = find(taro.post("/account/upload-key"))
    assert find(taro.post("/account/upload-key")) == first  # the same one again
    second = find(taro.post("/account/upload-key", data={"replace": "true"}))
    assert second != first
    assert send(client, {"X-API-Key": first}).status_code == 401
    assert send(client, {"X-API-Key": second}).status_code == 201
    assert admin.post("/account/upload-key").status_code == 403  # only students' agents send work


def test_the_key_is_never_stored_as_it_is(engine, taro, key):
    user = every(engine, User)[-1]
    secret = key["X-API-Key"]
    assert user.upload_key_hash == token_hash(secret) and secret not in user.upload_key_encrypted


def test_without_a_valid_key_nothing_is_accepted(client, engine, course):
    for headers in ({}, {"X-API-Key": "nope"}, {"X-API-Key": ""}):
        assert client.post("/api/v2/outputs", data={"title": "x", "agent": "x", "text": "x"}, headers=headers).status_code == 401
        assert client.get("/api/v2/me", headers=headers).status_code == 401
    assert every(engine, AgentOutput) == []


# --- Agents sending work ------------------------------------------------------------


def test_an_output_lands_on_its_members_page(engine, client, taro, hanako, key, course):
    reply = send(client, key, title="Q3 margin review", kind="Weekly result", data_points='["Nikkei 225", "Q3 results"]',
                 files={"files": ("report.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert reply.status_code == 201 and reply.json()["page"] == f"/classes/{course}/people/{taro.id}"
    output = every(engine, AgentOutput)[0]
    assert output.kind == "weekly" and output.data_points == {"market": ["Nikkei 225"], "company": ["Q3 results"]}
    page = page_of(hanako, course, taro)  # other members see it, under Taro's name
    assert "Q3 margin review" in page and "Yamada Taro" in page and "Earnings reader" in page and "PDF" in page
    one = hanako.get(f"/agent-outputs/{output.id}").text
    assert "report.pdf" in one and "Nikkei 225" in one and "Delete" not in one
    assert "Q3 margin review" in hanako.get("/classes").text  # new this week


def test_the_class_can_be_left_out_only_when_its_clear(client, taro, key, create_class):
    from web import today_jst
    now = today_jst()
    current = dict(start=(now.month, now.year), end=(now.month, now.year), enrolled_gens=[9])
    one = create_class(title="One", **current)
    assert send(client, key).json()["class_id"] == one
    two = create_class(title="Two", **current)
    refused = send(client, key)
    assert refused.status_code == 422 and "One" in refused.json()["detail"] and str(two) in refused.json()["detail"]
    assert send(client, key, class_id=two).json()["class_id"] == two
    not_mine = create_class(title="Other", enrolled_gens=[3])
    assert send(client, key, class_id=not_mine).status_code == 404
    assert [c["id"] for c in client.get("/api/v2/me", headers=key).json()["classes"]] == [two, one]


def test_bad_uploads_are_refused_with_a_reason_and_leave_nothing(engine, client, key, course):
    big = {"files": ("big.pdf", b"x" * (5 * 1024 * 1024 + 1), "application/pdf")}
    assert send(client, key, class_id=course, files=big).status_code == 413
    for bad, why in (({"title": " "}, "title"), ({"text": ""}, "file"), ({"agent": " "}, "agent"), ({"data_points": "{"}, "JSON")):
        reply = send(client, key, class_id=course, **bad)
        assert reply.status_code == 422 and why.lower() in str(reply.json()["detail"]).lower(), bad
    assert every(engine, AgentOutput) == [] and every(engine, AgentName) == [] and every(engine, StoredFile) == []


def graph(engine, company):
    """What the graph of that company shows: [(week, value)], oldest first."""
    with Session(engine) as db:
        found = [row for row in forecasts.rows(db, forecasts.load(db, 1)) if row.latest.company == company]
        assert len(found) <= 1
        return [(p.week, p.value) for p in found[0].points if p.value is not None] if found else []


def give_history(engine, number, values):
    """Saved weeks before this one, as if the agent had set the monitor each week."""
    now = utc_now()
    weeks = forecasts.last_weeks(len(values) + 1, now)
    with Session(engine) as db:
        kept = db.get(AgentMonitor, number)
        kept.history = {week: [float(value), "JPY", (now - timedelta(weeks=len(values) - n)).isoformat()]
                        for n, (week, value) in enumerate(zip(weeks, values))} | kept.history
        db.add(kept)
        db.commit()
    return weeks


def test_a_monitor_is_always_the_newest(engine, client, taro, key, course):
    monitor(client, key, "Other", "3", class_id=course)
    monitor(client, key, class_id=course)
    monitor(client, key, "fair VALUE", "1,300 JPY", class_id=course, forecast="true", company="Toyota")
    kept = {m.name: m for m in every(engine, AgentMonitor)}
    assert kept["Fair value"].value == "1,300 JPY" and kept["Fair value"].is_forecast and len(kept) == 2
    page = page_of(taro, course, taro)
    assert "1,240 JPY" not in page
    assert page.index("Fair value</span>") < page.index("Other</span>")  # the forecast sorts first


def test_marking_a_monitor_shows_its_whole_history_in_place_of_the_forecasts(engine, client, taro, hanako, key, course):
    number = monitor(client, key, value="1,240 JPY", class_id=course).json()["id"]
    weeks = give_history(engine, number, [1001, 1002, 1003])
    for week, value in zip(weeks, (5551, 5552, 5553, 5554)):
        client.post("/api/v2/forecasts", headers=key, json={"agent": "Earnings reader", "company": "Toyota", "stock": "7203",
                    "value": value, "week": week, "view": "Overweight", "class_id": course})
    assert [value for _, value in graph(engine, "Toyota")] == [5551, 5552, 5553, 5554]
    old_link = f"/forecasts/{every(engine, AgentForecast)[0].id}"

    taro.post(f"/monitors/{number}/mark", data={"forecast_of": "7203"})
    assert graph(engine, "Toyota") == list(zip(weeks, (1001, 1002, 1003, 1240)))  # every week, not only this one
    pages = [page_of(taro, course, taro), hanako.get(f"/classes/{course}?tab=forecasts").text,
             hanako.get(f"/monitors/{number}/forecast").text, hanako.get(old_link).text]
    for page in pages:
        assert all(f"1,00{n}" in page for n in (1, 2, 3)) and "1,240" in page and "5,55" not in page
    assert f"/monitors/{number}/forecast" in pages[0] and f"/monitors/{number}/forecast" in pages[1]

    about = taro.get(f"/agents/{every(engine, AgentName)[0].id}/about").text
    assert f'href="/monitors/{number}/forecast"' in about and "/forecasts/None" not in about
    monitor(client, key, value="1,310 JPY", class_id=course)  # set again by the agent: the mark and the history stay
    assert graph(engine, "Toyota") == list(zip(weeks, (1001, 1002, 1003, 1310)))
    add(taro, course, pick="monitor", agent="Earnings reader", monitor="Fair value", value="1,320 JPY")  # and by hand, not ticked
    assert graph(engine, "Toyota")[-1] == (weeks[3], 1320) and every(engine, AgentMonitor)[0].is_forecast
    monitor(client, key, value="waiting for results", class_id=course)  # no number: the last one stays
    assert graph(engine, "Toyota")[-1] == (weeks[3], 1320)

    taro.post(f"/monitors/{number}/unmark")
    assert [value for _, value in graph(engine, "Toyota")] == [5551, 5552, 5553, 5554]  # what was sent is still there
    away = hanako.get(f"/monitors/{number}/forecast", follow_redirects=False)
    assert away.status_code == 303 and away.headers["location"].endswith("show=monitors")


def test_every_monitor_keeps_its_history_marked_or_not(engine, client, key, course):
    number = monitor(client, key, value="10", class_id=course).json()["id"]
    weeks = give_history(engine, number, range(1, 30))
    monitor(client, key, value="11", class_id=course)
    history = every(engine, AgentMonitor)[0].history
    assert len(history) == 26 and history[weeks[-1]][:2] == [11, ""] and history[weeks[-2]][:2] == [29, "JPY"]


def test_only_one_monitor_is_the_forecast(engine, client, taro, hanako, key, course):
    first = monitor(client, key, "One", "10", class_id=course, forecast="true", company="A").json()["id"]
    second = monitor(client, key, "Two", "20", class_id=course).json()["id"]
    give_history(engine, first, [8, 9])
    give_history(engine, second, [18, 19])
    values = lambda company: [value for _, value in graph(engine, company)]  # noqa: E731
    marked = lambda: [m.name for m in every(engine, AgentMonitor) if m.is_forecast]  # noqa: E731
    assert values("A") == [8, 9, 10]
    assert "<strong>One</strong> is unmarked" in taro.get(f"/monitors/{second}/mark").text
    assert hanako.get(f"/monitors/{second}/mark").status_code == 403
    assert hanako.post(f"/monitors/{second}/mark").status_code == 403 and hanako.post(f"/monitors/{first}/unmark").status_code == 403
    taro.post(f"/monitors/{second}/mark", data={"forecast_of": "A".casefold()})
    assert marked() == ["Two"] and values("A") == [18, 19, 20]  # the same graph, now the other monitor's history
    monitor(client, key, "One", "12", class_id=course, forecast="true")  # an agent moves the mark back, to the same company
    assert marked() == ["One"] and values("A") == [8, 9, 12]
    taro.post(f"/monitors/{first}/delete")
    assert values("A") == [] and every(engine, AgentForecast) == []  # nothing was ever copied


def test_what_the_agent_said_that_week_stays_beside_the_monitor(engine, client, taro, key, course):
    client.post("/api/v2/forecasts", headers=key, json={
        "agent": "a", "company": "Toyota", "value": 100, "unit": "JPY", "view": "Overweight", "reason": "Strong yen",
        "data_points": ["Nikkei 225"], "class_id": course})
    monitor(client, key, value="100", class_id=course, forecast="true")  # the only company: no need to say it
    load = lambda: forecasts.load(Session(engine), course)[0][0]  # noqa: E731
    assert (load().unit, load().view, load().reason) == ("JPY", "Overweight", "Strong yen") and load().data_points
    monitor(client, key, value="105", class_id=course)
    assert (load().value, load().view, load().reason) == (105, "Overweight", None)  # the reason was for another number


def test_a_stock_code_added_later_keeps_one_graph(engine, client, taro, key, course):
    number = monitor(client, key, value="100", class_id=course, forecast="true", company="Toyota").json()["id"]
    weeks = forecasts.last_weeks(2)
    sent = {"agent": "a", "company": "toyota", "value": 90, "week": weeks[0], "class_id": course}
    client.post("/api/v2/forecasts", json=sent | {"stock": "7203"}, headers=key)
    client.post("/api/v2/forecasts", json=sent | {"value": 95}, headers=key)  # left out again: still the same company
    assert {f.stock for f in every(engine, AgentForecast)} == {"7203"} and every(engine, AgentMonitor)[0].stock == "7203"
    assert graph(engine, "Toyota") == [(weeks[1], 100)] and page_of(taro, course, taro).count("Forecast: ") == 1
    taro.post(f"/monitors/{number}/mark", data={"forecast_of": "new", "forecast_company": "Deal"})
    taro.post(f"/monitors/{number}/mark", data={"forecast_of": "new", "forecast_company": "Deal", "forecast_stock": "8801"})
    client.post("/api/v2/forecasts", json=sent | {"company": "deal"}, headers=key)  # a company only the monitor knows
    assert every(engine, AgentMonitor)[0].stock == "8801" and every(engine, AgentForecast)[-1].stock == "8801"


def test_an_agents_own_price_needs_a_title_and_no_yahoo_price(engine, client, key, course, market):
    market["7203.T"] = ("JPY", {utc_now().date(): 3540.0})

    def send_it(**more):
        reply = client.post("/api/v2/forecasts", headers=key, json={
            "agent": "a", "company": "Office rent", "value": 500, "class_id": course} | more)
        return reply.status_code, reply.json().get("detail", "")

    assert send_it(reported_price="20,800", price_name="Average rent")[0] == 201
    assert send_it(reported_price=0, price_name="Balance")[0] == 201
    for more, why in (({"reported_price": 20800}, "price_name"), ({"price_name": "Average rent"}, "must be a number"),
                      ({"reported_price": 1, "price_name": "x" * 61}, "60"),
                      ({"reported_price": 1, "price_name": "Mine", "stock": "7203"}, "Yahoo Finance")):
        status, detail = send_it(**more)
        assert status == 422 and why in detail, more
    assert send_it(company="Private KK", stock="9999", reported_price=5, price_name="Last round")[0] == 201  # Yahoo has no 9999
    assert [(f.reported_market, f.reported_name) for f in every(engine, AgentForecast)] == [
        (20800, "Average rent"), (0, "Balance"), (5, "Last round")]


def test_a_monitor_can_report_its_own_price_too(engine, client, taro, key, course, market):
    market["7203.T"] = ("JPY", {utc_now().date(): 3540.0})
    sent = {"class_id": course, "forecast": "true", "company": "Office rent"}
    number = monitor(client, key, "Rent", "21,500 JPY", reported_price="20800", price_name="Average rent", **sent).json()["id"]
    give_history(engine, number, [21000, 21200])
    monitor(client, key, "Rent", "21,600 JPY", class_id=course)  # the same week without it: the price stays
    with Session(engine) as db:
        row = forecasts.rows(db, forecasts.load(db, course))[0]
    assert (row.today, row.price_name, row.reported, row.points[-1].value) == (20800, "Average rent", True, 21600)
    assert "Average rent" in page_of(taro, course, taro)
    refused = monitor(client, key, "Rent", "3,900 JPY", reported_price="1", price_name="Mine", **sent | {"company": "Toyota",
                      "stock": "7203"})
    assert refused.status_code == 422 and "Yahoo" in refused.json()["detail"]
    assert monitor(client, key, "Note", "fine", reported_price="1", price_name="Mine", class_id=course).status_code == 422
    assert [m.name for m in every(engine, AgentMonitor)] == ["Rent"] and every(engine, AgentMonitor)[0].company == "Office rent"


def test_the_prompt_version_is_filled_in_and_matches_the_api(client, taro, key, course):
    reply = taro.get(f"/classes/{course}/dashboard_connector_prompt.md")
    text = reply.text
    assert reply.status_code == 200 and "attachment" in reply.headers["content-disposition"]
    assert "[DASHBOARD" not in text and "http://testserver/api/v2/me" in text and key["X-API-Key"] not in text
    assert "Send your work to the Fukuhara" in taro.get(f"/classes/{course}/agent-outputs/new").text
    bodies = re.findall(r"<<'JSON'\n(.*?)\nJSON", text, re.S)
    assert len(bodies) == 2
    for body in bodies:
        assert client.post("/api/v2/forecasts", content=body, headers=key | {"Content-Type": "application/json"}).status_code == 201
    for path, blocks in (("outputs", 1), ("monitors", 1)):
        block = next(b for b in re.findall(r"```bash\n(.*?)```", text, re.S) if f"/api/v2/{path}" in b)
        words = shlex.split(block.replace("\\\n", " "))
        form = dict(words[at + 1].split("=", 1) for at, word in enumerate(words) if word in ("-F", "--form-string"))
        send_form = client.post if path == "outputs" else client.put
        assert form["class_id"] == str(course) and send_form(f"/api/v2/{path}", data=form, headers=key).status_code in (200, 201)


def test_what_cannot_be_the_forecast(engine, client, taro, key, course):
    for value in ("fine", "2026-12-27", "1.5M"):
        reply = monitor(client, key, "Status", value, class_id=course, forecast="true", company="A")
        assert reply.status_code == 422 and "number" in reply.json()["detail"]
    assert "Say which company" in monitor(client, key, "New", "5", class_id=course, forecast="true").json()["detail"]
    assert every(engine, AgentMonitor) == [] and every(engine, AgentForecast) == []
    number = monitor(client, key, "Status", "fine", class_id=course).json()["id"]
    refused = taro.post(f"/monitors/{number}/mark", data={"forecast_of": "new", "forecast_company": "Typed"})
    assert refused.status_code == 400 and "Typed" in refused.text


def test_a_monitors_old_file_goes_when_its_replaced(engine, client, key, course):
    for name in ("one.pdf", "two.pdf"):
        client.put("/api/v2/monitors", data={"name": "Table", "agent": "a", "class_id": course}, headers=key,
                   files={"file": (name, b"%PDF-1.4", "application/pdf")})
    assert [f.filename for f in every(engine, StoredFile)] == ["two.pdf"]


def test_the_connector_file_works_against_the_api(client, key, course, monkeypatch, tmp_path):
    from connector import dashboard_connector as connector

    monkeypatch.setenv("DASHBOARD_URL", "http://testserver")
    monkeypatch.setenv("DASHBOARD_UPLOAD_KEY", key["X-API-Key"])
    monkeypatch.setenv("DASHBOARD_CLASS", str(course))
    monkeypatch.setattr(connector.time, "sleep", lambda seconds: None)

    def request(method, url, timeout=None, **rest):
        reply = client.request(method, url.replace("http://testserver", ""), **rest)
        reply.ok = reply.status_code < 400
        return reply

    monkeypatch.setattr(connector.requests, "request", request)
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4")
    assert connector.check()["name"] == "Yamada Taro"
    assert connector.submit_output(report, title="Q3", agent="Reader", data_points=["Nikkei 225"])["class_id"] == course
    assert connector.submit_output([report, report], title="Two", agent="Reader", kind="Debate")["id"]
    assert connector.submit_forecast("Toyota", 3900, stock="7203", view="Overweight", agent="Reader")["id"]
    assert connector.submit_forecast("Office rent", 21500, agent="Reader", reported_price=20800, price_name="Average rent")["id"]
    assert connector.set_monitor("Rent", 21500, agent="Reader", reported_price=20800, price_name="Average rent")["id"]
    assert connector.set_monitor("Fair value", 3900, forecast=True, company="Toyota", agent="Reader")["id"]
    assert connector.set_monitor("Table", file=report, agent="Reader")["id"]
    with pytest.raises(connector.DashboardError, match="title"):
        connector.submit_output(text="x", title=" ", agent="Reader")
    with pytest.raises(connector.DashboardError, match="no file"):
        connector.submit_output("missing.pdf", title="x", agent="Reader")


# --- Agents that still use their own key from before v2 ---------------------------------


@pytest.fixture
def old_key(engine, taro, course):
    with Session(engine) as db:
        db.add(AgentName(owner_id=taro.id, course_id=course, name="Veteran", old_key_hash=token_hash("old-agent-key-0123456789")))
        db.commit()
    return {"X-API-Key": "old-agent-key-0123456789"}


def test_older_agents_keep_sending(engine, client, old_key, course):
    assert client.post("/api/state", json={}, headers=old_key).json()["paused"] is False
    assert client.post("/api/events", json={"message": "x"}, headers=old_key).status_code == 201
    assert client.get("/api/commands", headers=old_key).json() == []
    client.post("/api/outputs", json={"category": "Weekly result", "content": "# Margins held\nBecause..."}, headers=old_key)
    client.post("/api/outputs/file", data={"category": "Debate"}, files={"file": ("d.md", b"# x", "text/markdown")}, headers=old_key)
    client.post("/api/outputs", headers=old_key, json={"category": "Forecast", "content": {
        "target": "Mitsui Fudosan (8801)", "value": 1500, "unit": "JPY", "view": "Overweight", "week": "2026-W52", "market": "1,400"}})
    client.put("/api/monitors", json={"name": "Data points", "content": {}}, headers=old_key)
    client.put("/api/monitors", json={"name": "Cash", "content": 5}, headers=old_key)
    assert [(o.kind, o.title) for o in every(engine, AgentOutput)] == [("weekly", "Margins held"), ("debate", "d.md")]
    forecast = every(engine, AgentForecast)[0]
    assert (forecast.company, forecast.stock, forecast.value, forecast.week) == ("Mitsui Fudosan", "8801", 1500, "2026-W52")
    assert forecast.reported_market == 1400
    assert [m.name for m in every(engine, AgentMonitor)] == ["Cash"]


def test_old_and_new_keys_are_not_mixed_up(client, key, old_key, course):
    assert client.post("/api/outputs", json={"category": "x", "content": "x"}, headers=key).status_code == 401
    assert send(client, old_key, class_id=course).status_code == 401


def test_a_long_list_shows_the_newest_first_and_all_on_request(client, taro, key, course, monkeypatch):
    monkeypatch.setattr("routes.outputs.OUTPUTS_LISTED", 2)
    for n in range(3):
        send(client, key, title=f"Output number {n}", class_id=course)
    page = page_of(taro, course, taro)
    assert "Output number 2" in page and "Output number 0" not in page and "List all 3" in page and "Outputs 3" in page
    page = taro.get(f"/classes/{course}/people/{taro.id}?show=outputs&older=true").text
    assert "Output number 0" in page and "List all" not in page


def test_a_member_orders_and_hides_their_own_monitors(engine, client, taro, hanako, admin, key, course):
    ids = [monitor(client, key, name, "1", class_id=course).json()["id"] for name in ("One", "Two", "Three")]
    order = lambda page: re.findall(r'data-mon="(\d+)"', page.split("data-hidden")[0])  # noqa: E731
    arrange = f"/classes/{course}/monitors/arrange"
    assert taro.post(arrange, data={"shown": [ids[2], ids[0]], "hidden": [ids[1]]}).status_code == 204
    own, others = page_of(taro, course, taro), page_of(hanako, course, taro)
    assert order(own) == order(others) == [str(ids[2]), str(ids[0])]
    assert "Two" in own.split("data-hidden")[1] and "data-arrange" in own and "Monitors 2" in own
    for page in (others, page_of(admin, course, taro)):  # hidden from everyone else, without a trace
        assert "Two" not in page and "data-arrange" not in page and "Hidden monitors" not in page and "Monitors 2" in page
    monitor(client, key, "Two", "5", class_id=course)  # still updated, still hidden
    monitor(client, key, "New", "6", class_id=course)  # a new one comes last
    page = page_of(taro, course, taro)
    assert len(order(page)) == 3 and order(page)[:2] == [str(ids[2]), str(ids[0])]
    # Someone else's ids are ignored; the order of a class you can't see can't be sent.
    for other in (hanako, admin):
        other.post(arrange, data={"shown": ids[:1], "hidden": ids[1:]})
        assert [m.hidden for m in every(engine, AgentMonitor)] == [False, True, False, False]
        assert order(page_of(other, course, taro)) == order(page_of(taro, course, taro)) == order(page)
    assert taro.post("/classes/999/monitors/arrange", data={"shown": ids}).status_code == 404
    taro.post(arrange, data={"shown": ids})
    assert "Two" in page_of(hanako, course, taro)


def test_outputs_and_monitors_open_in_a_popup(engine, client, taro, hanako, guest, key, course):
    files = [("files", ("page.html", b"<h1>Hi</h1>", "text/html")), ("files", ("book.xlsx", b"PK", "application/zip")),
             ("files", ("chart.png", b"\x89PNG", "image/png"))]
    number = send(client, key, title="With files", files=files, class_id=course).json()["id"]
    words = send(client, key, title="With words", text="<b>Plain</b>", class_id=course).json()["id"]
    ids = {f.filename: f.id for f in every(engine, StoredFile)}
    popup = hanako.get(f"/agent-outputs/{number}/popup?file={ids['chart.png']}").text
    assert f'src="/files/{ids["page.html"]}/preview"' in popup and "at: 2" in popup and "can't be shown here" in popup
    assert f'src="/files/{ids["chart.png"]}"' in popup and f'/files/{ids["book.xlsx"]}/preview' not in popup
    assert "&lt;b&gt;Plain&lt;/b&gt;" in hanako.get(f"/agent-outputs/{words}/popup").text  # never as HTML
    assert f'data-popup="/agent-outputs/{number}/popup?file={ids["page.html"]}"' in hanako.get(f"/agent-outputs/{number}").text
    assert guest.get(f"/agent-outputs/{number}/popup").status_code == 403
    shown = client.put("/api/v2/monitors", data={"name": "Page", "agent": "Earnings reader", "class_id": course},
                       files={"file": ("live.html", b"<p>1</p>", "text/html")}, headers=key).json()["id"]
    stored = {f.filename: f.id for f in every(engine, StoredFile)}["live.html"]
    assert f'data-popup="/monitors/{shown}/popup"' in page_of(hanako, course, taro)
    assert f"/files/{stored}/preview" in hanako.get(f"/monitors/{shown}/popup").text
    # Hidden: its popup and its file are only for its member.
    taro.post(f"/classes/{course}/monitors/arrange", data={"hidden": [shown]})
    for address in (f"/monitors/{shown}/popup", f"/files/{stored}", f"/files/{stored}/preview"):
        assert hanako.get(address).status_code == 404 and taro.get(address).status_code == 200


# --- Adding by hand -----------------------------------------------------------------


def add(person, course, **fields):
    return person.post(f"/classes/{course}/agent-outputs", data={"agent": "new", "new_agent": "Reader"} | fields)


def test_adding_each_kind_by_hand(engine, taro, course):
    form = taro.get(f"/classes/{course}/agent-outputs/new?pick=forecast").text
    assert "Let your agent send it" in form and "dashboard_connector.py" in form
    assert "HX-Redirect" in add(taro, course, title="By hand", kind="debate", text="Bull and bear",
                                points="Nikkei 225\nCompany data: Q3 briefing").headers
    assert "HX-Redirect" in add(taro, course, pick="forecast", agent="Reader", company="Toyota", price="¥3,900",
                                stock="7203", view="Overweight").headers
    assert "HX-Redirect" in add(taro, course, pick="monitor", agent="Reader", monitor="new", new_monitor="Fair value",
                                value="3,900 JPY", is_forecast="true", forecast_of="7203").headers
    output, forecast, value = every(engine, AgentOutput)[0], every(engine, AgentForecast)[0], every(engine, AgentMonitor)[0]
    assert output.kind == "debate" and output.data_points["company"] == ["Q3 briefing"]
    assert (forecast.value, forecast.stock) == (3900, "7203") and value.is_forecast
    assert len(every(engine, AgentName)) == 1  # one agent, whatever it made


def test_a_refused_form_keeps_what_was_typed(engine, taro, course):
    page = add(taro, course, title="Typed title", redang="https://evil.example.com/a", text="Typed text")
    assert page.status_code == 400 and "must start with" in page.text
    assert "Typed title" in page.text and "Typed text" in page.text and every(engine, AgentName) == []


def test_only_the_member_adds_to_their_page(admin, taro, make_person, course):
    outsider = make_person("student", "outsider", gen=3)
    for person in (admin, outsider):
        assert add(person, course, title="x", text="x").status_code == 403
        assert "Add agent output" not in page_of(person, course, taro)
    assert "Add agent output" in page_of(taro, course, taro)


def test_who_can_delete(engine, client, admin, taro, hanako, key, course):
    first, second = (send(client, key, class_id=course).json()["id"] for _ in range(2))
    value = monitor(client, key, class_id=course).json()["id"]
    for url in (f"/agent-outputs/{first}/delete", f"/monitors/{value}/delete"):
        assert hanako.post(url).status_code == 403
        assert taro.post(url).status_code == 200
    assert admin.post(f"/agent-outputs/{second}/delete").status_code == 200
    assert every(engine, AgentOutput) == [] and every(engine, AgentMonitor) == []


# --- The page ----------------------------------------------------------------------


def test_your_own_page_says_you(taro, hanako, course):
    own, other = page_of(taro, course, taro), page_of(hanako, course, taro)
    assert 'aria-label="You"' in own and 'aria-label="You"' not in other
    assert [m for m in re.findall(r'data-show="(\w+)"', own)][-1] == "composition"


def test_pages_of_people_outside_the_class_are_not_found(client, admin, taro, make_person, course):
    outsider = make_person("student", "outsider", gen=3)
    assert taro.get(f"/classes/{course}/people/{outsider.id}").status_code == 404
    assert taro.get(f"/classes/{course}/people/{admin.id}").status_code == 404
    assert taro.get(f"/classes/{course}/people/9999").status_code == 404
    assert taro.get(f"/classes/{course}/agents/{taro.id}", follow_redirects=False).headers["location"].endswith(f"/people/{taro.id}")


def test_a_hidden_class_hides_its_agents_work(engine, client, admin, taro, hanako, key, create_class):
    course = create_class(enrolled_users=[taro.id], hidden_users=[hanako.id])
    output = send(client, key, class_id=course).json()["id"]
    for url in (f"/classes/{course}/people/{taro.id}", f"/agent-outputs/{output}", "/agents/1/about"):
        assert taro.get(url).status_code == 200 and hanako.get(url).status_code == 404, url
    assert "Q3 margin review" not in hanako.get("/classes").text


def test_what_agents_send_is_shown_as_text(client, taro, key, course):
    bad = "<script>alert(1)</script>"
    output = send(client, key, class_id=course, title=bad, agent=bad, text=bad, data_points=f'["{bad}"]').json()["id"]
    monitor(client, key, bad, bad, bad, class_id=course)
    client.post("/api/v2/forecasts", headers=key, json={"agent": bad, "company": bad, "value": 5, "unit": bad, "view": bad,
                "reason": bad, "evidence": [{"title": bad, "url": "javascript:alert(1)"}], "class_id": course})
    for url in ("/classes", f"/classes/{course}?tab=outputs", f"/classes/{course}?tab=forecasts",
                f"/classes/{course}/people/{taro.id}", f"/agent-outputs/{output}", "/forecasts/1", "/agents/1/about",
                f"/classes/{course}/agent-outputs/new"):
        page = taro.get(url).text
        assert bad not in page and 'href="javascript:' not in page, url


# --- An agent's settings, and links ---------------------------------------------------


def test_naming_linking_and_joining_agents(engine, client, taro, hanako, key, course):
    send(client, key, class_id=course, agent="Reader")
    send(client, key, class_id=course, agent="Earnings Reader")
    monitor(client, key, class_id=course, agent="Earnings Reader")
    first, second = (a.id for a in every(engine, AgentName))
    assert hanako.post(f"/agents/{first}/settings", data={"name": "x"}).status_code == 403
    assert "Settings for your agent" in taro.get(f"/agents/{first}/about").text
    assert "Settings for your agent" not in hanako.get(f"/agents/{first}/about").text
    assert "already have an agent" in taro.post(f"/agents/{first}/settings", data={"name": "earnings reader"}).text
    assert taro.post(f"/agents/{first}/settings", data={"name": "R", "redang": "https://example.com"}).status_code == 400
    taro.post(f"/agents/{first}/settings", data={"name": "Reader 1", "redang": "https://redang-tokyo.vercel.app/a/1"})
    assert "https://redang-tokyo.vercel.app/a/1" in page_of(hanako, course, taro)
    taro.post(f"/agents/{first}/settings", data={"join": str(second)})
    agents = every(engine, AgentName)
    assert [a.name for a in agents] == ["Earnings Reader"] and agents[0].redang_url.endswith("/a/1")
    assert {o.agent_id for o in every(engine, AgentOutput)} == {second}


def test_linked_dashboards(engine, taro, hanako, course):
    for bad in ("javascript:alert(1)", "ftp://x", ""):
        assert "HX-Redirect" not in taro.post(f"/classes/{course}/links", data={"url": bad}).headers
    taro.post(f"/classes/{course}/links", data={"url": "https://example.com/model", "label": "Model", "kind": "repo"})
    link = every(engine, DashboardLink)[0]
    assert "https://example.com/model" in page_of(hanako, course, taro)
    assert hanako.post(f"/links/{link.id}/delete").status_code == 403
    taro.post(f"/links/{link.id}/delete")
    assert every(engine, DashboardLink) == []
