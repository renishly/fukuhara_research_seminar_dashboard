"""Pages stay cheap: few database lookups however much there is, and nothing
written when someone only looks (but the time they saw a class)."""

import pytest
from sqlalchemy import event

from conftest import send
from test_coursework import post_task, submit


@pytest.fixture
def statements(engine):
    seen = []
    listener = lambda conn, cursor, statement, *rest: seen.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    yield seen
    event.remove(engine, "before_cursor_execute", listener)


@pytest.fixture
def busy_class(client, admin, make_person, create_class, upload_key):
    """A class with a few people, tasks, submissions and agents' work."""
    course = create_class(enrolled_gens=[8, 9])
    people = [make_person("student", f"student{n}", f"Student {n}", gen=8 + n % 2) for n in range(5)]
    for n in range(4):
        post_task(admin, course, "exams" if n % 2 else "assignments", title=f"Task {n}", hours=n)
    for person in people:
        submit(person, course)
        key = upload_key(person)
        for n in range(3):
            send(client, key, title=f"Output {n}", agent=f"Agent {n}")
            client.post("/api/v2/forecasts", json={"agent": "a", "company": f"Company {n}", "value": n}, headers=key)
            client.put("/api/v2/monitors", data={"agent": "a", "name": f"M {n}", "value": "1"}, headers=key)
    return course, people


def test_pages_need_few_lookups_and_write_nothing(busy_class, statements):
    course, people = busy_class
    pages = ["/classes", f"/classes/{course}?tab=coursework", f"/classes/{course}?tab=outputs",
             f"/classes/{course}?tab=forecasts", f"/classes/{course}/people/{people[0].id}",
             f"/classes/{course}/people/{people[1].id}", f"/classes/{course}/assignments",
             f"/classes/{course}/assignments/students/{people[1].id}", "/agent-outputs/1", "/forecasts/1"]
    for url in pages:
        people[0].get(url)  # the first look may note that the class was seen
    for url in pages:
        statements.clear()
        assert people[0].get(url).status_code == 200
        assert len(statements) <= 14, f"{url}: {len(statements)} lookups\n" + "\n".join(statements)
        changed = [s for s in statements if s.lstrip().split(" ")[0].upper() in ("INSERT", "UPDATE", "DELETE")]
        assert all("classvisit" in s for s in changed), url  # only "you saw this class just now"
