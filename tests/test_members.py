"""The Members page (admins)."""

import os
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from conftest import PASSWORD, send
from db import AgentForecast, AgentMonitor, AgentName, AgentOutput, Gen, StoredFile, Submission, User
from main import app
from test_coursework import submit



def user(engine, user_id) -> User | None:
    with Session(engine) as db:
        return db.get(User, user_id)


def test_members_page_groups_accounts_and_shows_storage(admin, make_person):
    make_person("student", "nine", "Nine Student", gen=9)
    make_person("student", "eight", "Eight Student", gen=8)
    page = admin.get("/members").text
    assert page.index("Admins") < page.index("Gen 12") < page.index("Nine Student") < page.index("Eight Student")
    assert "File storage" in page and "900.0 MB" in page


def test_admin_changes_name_and_gen(engine, admin, make_person):
    student = make_person("student", "taro", "Taro", gen=9)
    admin.post(f"/members/{student.id}/name", data={"full_name": "Taro Yamada"})
    with Session(engine) as db:
        gen8 = db.exec(select(Gen).where(Gen.number == 8)).one()
    admin.post(f"/members/{student.id}/gen", data={"gen_id": gen8.id})
    changed = user(engine, student.id)
    assert changed.full_name == "Taro Yamada" and changed.gen_id == gen8.id
    assert changed.guest_number == 1  # a fresh number in the new gen


def test_reset_password_shows_it_once_and_signs_the_member_out(engine, admin, make_person):
    student = make_person("student", "taro")
    page = admin.post(f"/members/{student.id}/reset-password").text
    temporary = page.split('<code class="select-all text-base">')[1].split("</code>")[0]
    assert student.get("/classes", follow_redirects=False).status_code in (303, 401)
    fresh = TestClient(app)
    assert fresh.post("/login", data={"login_id": "taro", "password": temporary}, follow_redirects=False).status_code == 303
    assert temporary not in admin.get("/members").text  # shown only once


def test_delete_account_needs_the_admin_password_and_removes_their_data(engine, client, admin, make_person, create_class,
                                                                       upload_key):
    course = create_class(enrolled_gens=[9])
    student = make_person("student", "taro", gen=9)
    key = upload_key(student)
    submit(student, course)
    send(client, key, files={"files": ("a.pdf", b"%PDF-1.4", "application/pdf")})
    client.post("/api/v2/forecasts", json={"agent": "x", "company": "Toyota", "value": 1}, headers=key)
    client.put("/api/v2/monitors", data={"agent": "x", "name": "m", "value": "1"}, headers=key)
    student.post(f"/classes/{course}/links", data={"url": "https://example.com"})
    with Session(engine) as db:
        paths = [Path(os.environ["LOCAL_FILES_DIR"]) / f.storage_path for f in db.exec(select(StoredFile)).all()]
    assert paths and all(path.exists() for path in paths)
    wrong = admin.post(f"/members/{student.id}/delete", data={"password": "wrong-password"})
    assert "incorrect" in wrong.text and user(engine, student.id) is not None
    admin.post(f"/members/{student.id}/delete", data={"password": PASSWORD})
    assert user(engine, student.id) is None
    with Session(engine) as db:
        for model in (Submission, AgentName, AgentOutput, AgentForecast, AgentMonitor, StoredFile):
            assert db.exec(select(model)).all() == [], model
    assert not any(path.exists() for path in paths)
    assert send(client, key).status_code == 401  # their upload key stopped working


def test_admins_cannot_delete_themselves(engine, admin):
    page = admin.post(f"/members/{admin.id}/delete", data={"password": PASSWORD}).text
    assert "can&#39;t delete your own account" in page and user(engine, admin.id) is not None


def test_add_the_next_gen(engine, admin, make_person):
    admin.post("/gens")
    with Session(engine) as db:
        assert max(db.exec(select(Gen.number)).all()) == 13
    assert "Gen 13" in TestClient(app).get("/register").text
    assert make_person("student").post("/gens").status_code == 403


def test_members_page_shows_the_database_size(admin):
    page = admin.get("/members").text
    assert "Database" in page and "of 500.0 MB used" in page


# --- Storage breakdowns ------------------------------------------------------------------------


def test_file_storage_breakdown_by_type_class_person_agent_and_largest(engine, client, admin, make_person,
                                                                       create_class, upload_key):
    from usage import file_breakdown

    course = create_class(title="Methods", enrolled_gens=[9])
    taro = make_person("student", "taro", "Yamada Taro", gen=9)
    submit(taro, course, file=("essay.txt", b"x" * 3000, "text/plain"))
    send(client, upload_key(taro), agent="helper", files={"files": ("chart.png", b"y" * 1000, "image/png")})
    with Session(engine) as db:
        views = {view.key: view for view in file_breakdown(db)}
    by_type = {row.label: row.size for row in views["files-type"].rows}
    assert by_type == {"Submission files": 3000, "Agent output files": 1000}
    assert views["files-type"].total == 4000 and views["files-type"].rows[0].share == 75
    assert [(r.label, r.size) for r in views["files-class"].rows] == [("Methods", 4000)]
    assert [(r.label, r.size) for r in views["files-person"].rows] == [("Yamada Taro", 4000)]
    assert [(r.label, r.size) for r in views["files-agent"].rows] == [("helper (Yamada Taro)", 1000)]
    assert [r.label for r in views["files-largest"].rows] == ["essay.txt", "chart.png"]
    assert "Submission files · Methods · Yamada Taro" == views["files-largest"].rows[0].detail


def test_pie_gives_six_colours_then_other(engine):
    from usage import OTHER_COLOUR, SLICE_COLOURS, Row, View, finish

    view = finish(View("x", "Test", [Row(f"item {n}", 100 - n) for n in range(9)]))
    assert [s.colour for s in view.slices] == SLICE_COLOURS + [OTHER_COLOUR]
    assert view.slices[-1].label == "Other (3)" and view.slices[-1].size == 94 + 93 + 92
    assert abs(sum(s.share for s in view.slices) - 100) < 1e-9
    assert all(s.path.startswith("M ") for s in view.slices)
    whole = finish(View("y", "One", [Row("only", 5)]))  # a single slice is a whole ring
    assert whole.slices[0].path.count("M ") == 2


def test_database_breakdown_estimates_by_class_person_and_agent(engine, client, admin, make_person,
                                                                create_class, upload_key):
    from usage import database_breakdown

    course = create_class(title="Methods", enrolled_gens=[9])
    taro = make_person("student", "taro", "Yamada Taro", gen=9)
    send(client, upload_key(taro), agent="helper", text="z" * 500)
    submit(taro, course, text="w" * 200)
    with Session(engine) as db:
        views = {view.key: view for view in database_breakdown(db)}
    agent = dict((r.label, r.size) for r in views["db-agent"].rows)["helper (Yamada Taro)"]
    assert agent >= 505  # the output's text
    person = dict((r.label, r.size) for r in views["db-person"].rows)["Yamada Taro"]
    assert person >= agent + 200  # plus the text submission
    assert "Estimated" in views["db-class"].note


def test_breakdowns_are_for_admins_only(admin, make_person):
    for part in ("files", "database"):
        page = admin.get(f"/members/usage/{part}")
        assert page.status_code == 200 and "<html" not in page.text
    assert admin.get("/members/usage/other").status_code == 404
    assert make_person("student").get("/members/usage/files").status_code == 403
    assert make_person("guest").get("/members/usage/database").status_code == 403
    assert 'hx-get="/members/usage/files"' in admin.get("/members").text
