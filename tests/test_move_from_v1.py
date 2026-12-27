"""Moving to v2 on a copy of an older database, and retiring the old tables later."""

import json

import pytest
from sqlalchemy import inspect, text
from sqlmodel import Session, select

from db import (AgentForecast, AgentMonitor, AgentName, AgentOutput, Attachment, DashboardLink, SiteNote, StoredFile,
                create_db_and_tables)
from move_from_v1 import move
from security import token_hash

OLD = """
CREATE TABLE agent (id INTEGER PRIMARY KEY, owner_id INTEGER, course_id INTEGER, name VARCHAR, api_key_hash VARCHAR, api_key_encrypted VARCHAR, created_at DATETIME);
CREATE TABLE output (id INTEGER PRIMARY KEY, agent_id INTEGER, category VARCHAR, kind VARCHAR, value TEXT, file_id INTEGER, created_at DATETIME);
CREATE TABLE monitor (id INTEGER PRIMARY KEY, agent_id INTEGER, name VARCHAR, kind VARCHAR, value TEXT, file_id INTEGER, updated_at DATETIME, created_at DATETIME);
CREATE TABLE externallink (id INTEGER PRIMARY KEY, owner_id INTEGER, course_id INTEGER, url VARCHAR, kind VARCHAR, label VARCHAR, access VARCHAR, archived_at DATETIME, created_at DATETIME);
CREATE TABLE skilltree (id INTEGER PRIMARY KEY, agent_id INTEGER, content TEXT, view_file_id INTEGER);
"""
WHEN = "2026-12-23 03:00:00"  # a Wednesday: week 52


@pytest.fixture
def old(engine, make_person, create_class):
    """An older database: one student with two agents, their outputs, monitors, a link and a skill tree."""
    import io

    import storage

    course, taro = create_class(enrolled_gens=[9]), make_person("student", "taro", gen=9)
    with Session(engine) as db:
        files = [StoredFile(storage_path=storage.save(io.BytesIO(name.encode())), filename=name, content_type="text/plain",
                            size=len(name)) for name in ("report.pdf", "peers.csv", "tree.html")]
        db.add_all(files)
        db.commit()
        ids = {f.filename: f.id for f in files}
        db.delete(db.get(SiteNote, "moved_from_v1"))  # as if v2 never started on it
        db.commit()
    forecast = lambda **more: json.dumps({"target": "Mitsui Fudosan (8801)", "value": 1500, "unit": "JPY", "view": "Overweight",  # noqa: E731
                                          "why_changed": "Rents", "market": "1,400"} | more)
    rows = {
        "agent": [(1, taro.id, course, "Rent scout", token_hash("old-key-one"), "secret-a", WHEN),
                  (2, taro.id, course, "Data helper", token_hash("old-key-two"), "secret-b", WHEN)],
        "output": [(1, 1, "Weekly result", "text", "# Rents rose\nMore", None, "2026-12-21 03:00:00"),
                   (2, 1, "Reports", "file", "report.pdf", ids["report.pdf"], "2026-12-22 03:00:00"),
                   (3, 1, "Forecast", "json", forecast(), None, WHEN),
                   (4, 1, "Forecast", "json", '{"target": "x"}', None, "2026-12-20 03:00:00"),
                   (5, 2, "Agent debate", "json", '{"bull": 1}', None, WHEN)],
        "monitor": [(1, 1, "Status", "text", "fine", None, WHEN, WHEN), (2, 2, "Status", "text", "ok", None, WHEN, WHEN),
                    (3, 1, "Peers", "file", "peers.csv", ids["peers.csv"], WHEN, WHEN),
                    (4, 1, "Data points", "json", '{"data_points": {"Market prices": ["Nikkei 225"]}, "uses": ["data helper"]}', None, WHEN, WHEN),
                    (5, 2, "Data points", "json", '{"data_points": {"Market prices": ["TOPIX"], "News": 3}, "uses": [1]}', None, WHEN, WHEN),
                    (6, 1, "Run status", "json", "{}", None, WHEN, WHEN)],
        "externallink": [(1, taro.id, course, "https://example.com", "repo", "Code", "public", None, WHEN),
                         (2, taro.id, course, "https://old.example.com", "site", "Old", "public", WHEN, WHEN)],
        "skilltree": [(1, 1, "# Tree", ids["tree.html"])],
    }
    with engine.begin() as connection:
        for statement in OLD.strip().split(";"):
            if statement.strip():
                connection.execute(text(statement))
        for table, found in rows.items():
            for row in found:
                connection.exec_driver_sql(f"INSERT INTO {table} VALUES ({', '.join('?' * len(row))})", row)
    return taro, course


def test_everything_agents_made_moves_to_its_member(engine, old):
    taro, course = old
    create_db_and_tables(engine)  # what the site does when it starts
    with Session(engine) as db:
        outputs = db.exec(select(AgentOutput).order_by(AgentOutput.created_at)).all()
        assert [(o.kind, o.title) for o in outputs] == [("report", "Forecast"), ("weekly", "Rents rose"),
                                                        ("report", "report.pdf"), ("debate", "Agent debate")]
        assert all((o.owner_id, o.course_id) == (taro.id, course) for o in outputs)
        attached = db.exec(select(Attachment)).one()
        assert attached.output_id == outputs[2].id
        forecast = db.exec(select(AgentForecast)).one()
        assert (forecast.company, forecast.stock, forecast.value, forecast.week, forecast.reported_market) == (
            "Mitsui Fudosan", "8801", 1500, "2026-W52", 1400)
        # The scout's data points, with those of the agent it uses, are on its latest forecast.
        assert forecast.data_points == {"market": ["Nikkei 225", "TOPIX"], "news": 3}
        monitors = {m.name: m.value for m in db.exec(select(AgentMonitor)).all()}
        assert monitors == {"Status (Rent scout)": "fine", "Status (Data helper)": "ok", "Peers": "peers.csv"}
        assert [link.url for link in db.exec(select(DashboardLink)).all()] == ["https://example.com"]
    page = taro.get(f"/classes/{course}/people/{taro.id}").text
    assert "Rents rose" in page and "Mitsui Fudosan" in page and "peers.csv" in page


def test_it_moves_once_and_leaves_the_old_tables_alone(engine, old, client):
    create_db_and_tables(engine)
    with Session(engine) as db:
        assert move(db) is None
    create_db_and_tables(engine)
    with Session(engine) as db:
        assert len(db.exec(select(AgentName)).all()) == 2 and len(db.exec(select(AgentForecast)).all()) == 1
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM output")).scalar() == 5
    assert client.post("/api/state", json={}, headers={"X-API-Key": "old-key-one"}).status_code == 200  # old keys work


def test_if_moving_fails_nothing_is_half_done(engine, old, monkeypatch):
    import datapoints

    monkeypatch.setattr(datapoints, "clean", lambda raw: 1 / 0)
    with pytest.raises(ZeroDivisionError), Session(engine) as db:
        move(db)
    monkeypatch.undo()
    with Session(engine) as db:
        assert db.exec(select(AgentName)).all() == [] and db.get(SiteNote, "moved_from_v1") is None


def test_exporting_and_removing_the_old_tables(engine, old, tmp_path, monkeypatch):
    import zipfile

    from scripts import remove_old_tables as script

    zipped = tmp_path / "old.zip"
    with Session(engine) as db:
        tables = script.old_rows(db)
        assert "moved" in script.problem_with(db, zipped, tables)  # v2 hasn't started on it yet
    create_db_and_tables(engine)
    with Session(engine) as db:
        assert "Export first" in script.problem_with(db, zipped, tables)
        script.export(db, zipped)
        assert "already there" in script.export(db, zipped)
        assert script.problem_with(db, zipped, tables) is None
    with zipfile.ZipFile(zipped) as archive:
        everything = "".join(archive.read(n).decode() for n in archive.namelist())
        assert "# Tree" in everything and "secret-a" not in everything and token_hash("old-key-one") not in everything
        assert [n.split("-", 1)[1] for n in archive.namelist() if n.startswith("files/")] == ["tree.html"]
    with engine.begin() as connection:  # something new since the export: it has to be exported again
        connection.exec_driver_sql("INSERT INTO skilltree VALUES (2, 1, 'new', NULL)")
    with Session(engine) as db:
        tables = script.old_rows(db)
        assert "skilltree" in script.problem_with(db, zipped, tables)
        script.remove(db, tables)
    assert not set(inspect(engine).get_table_names()) & {"agent", "output", "monitor", "externallink", "skilltree"}
    with Session(engine) as db:
        assert sorted(f.filename for f in db.exec(select(StoredFile)).all()) == ["peers.csv", "report.pdf"]
        assert len(db.exec(select(AgentOutput)).all()) == 4


def test_a_new_database_has_nothing_to_move(engine):
    with Session(engine) as db:
        assert json.loads(db.get(SiteNote, "moved_from_v1").value)["outputs"] == 0
