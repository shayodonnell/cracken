"""Demo data script (app/seed.py)."""

import pytest

from app import seed
from app.models.group import Group
from app.models.nudge import Nudge
from app.models.owed_turn import OwedTurn
from app.models.task import Task
from app.models.user import User


def demo_group(db) -> Group:
    return db.query(Group).filter(Group.invite_code == seed.DEMO_INVITE_CODE).one()


def test_creates_demo_group_with_tasks(db):
    seed.seed_demo(db)

    group = demo_group(db)
    assert sorted(user.name for user in group.members) == [
        "Alex",
        "Jordan",
        "Riley",
        "Sam",
    ]
    tasks = db.query(Task).filter(Task.group_id == group.id).all()
    assert len(tasks) == 7
    # Everything but the finished one-off has a turn waiting
    assert sum(task.open_instance is not None for task in tasks) == 6
    assert db.query(OwedTurn).count() == 1
    assert db.query(Nudge).count() == 1


def test_refuses_to_run_twice(db):
    seed.seed_demo(db)
    with pytest.raises(seed.DemoExistsError):
        seed.seed_demo(db)


def test_reset_recreates_it(db):
    first = seed.seed_demo(db).id
    second = seed.seed_demo(db, reset=True).id

    assert first != second
    assert db.query(Group).filter(Group.invite_code == "DEMO1234").count() == 1
    emails = [u.email for u in db.query(User).filter(User.email.like("%@demo.example"))]
    assert len(emails) == 4


def test_demo_people_can_sign_in_and_see_tasks(db, client, outbox):
    seed.seed_demo(db)
    email = seed.demo_email("Alex")

    client.post("/api/v1/auth/email/start", json={"email": email})
    response = client.post(
        "/api/v1/auth/email/verify", json={"email": email, "code": outbox[email]}
    )
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

    group_id = demo_group(db).id
    tasks = client.get(f"/api/v1/groups/{group_id}/tasks", headers=headers)
    assert tasks.status_code == 200
    assert len(tasks.json()) == 7
    logbook = client.get(f"/api/v1/groups/{group_id}/completions", headers=headers)
    assert len(logbook.json()) == 5


def test_refuses_in_production(monkeypatch, capsys):
    monkeypatch.setattr(seed.settings, "ENVIRONMENT", "production")
    assert seed.main([]) == 1
    assert "production" in capsys.readouterr().err
