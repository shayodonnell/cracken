"""API tests for nudges."""

from datetime import datetime, timedelta

from tests.test_turns import create_task, iso, log

TUESDAY = datetime(2026, 1, 6, 8, 0)


def nudge(client, house, task_id, member):
    return client.post(f"{house.tasks_url}/{task_id}/nudge", headers=member.headers)


def my_nudges(client, house, member, **params):
    response = client.get(
        f"{nudges_url(house)}/me", params=params, headers=member.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def nudges_url(house):
    return f"/api/v1/groups/{house.group_id}/nudges"


def overdue_task(client, house, set_now, rotation, **fields):
    set_now(TUESDAY - timedelta(days=1))
    task = create_task(
        client,
        house,
        schedule_type="recurring",
        interval_days=7,
        assigned_user_ids=rotation,
        due_at=iso(TUESDAY),
        **fields,
    )
    set_now(TUESDAY + timedelta(hours=1))
    return task


def test_nudge_overdue_turn(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    response = nudge(client, house, task["id"], house.bob)
    assert response.status_code == 201, response.text
    [sent] = response.json()
    assert sent["to_user"]["id"] == house.alice.id
    assert sent["from_user"]["name"] == "Bob"
    assert sent["task_name"] == "Bins"
    assert sent["seen"] is False

    [received] = my_nudges(client, house, house.alice)
    assert received["id"] == sent["id"]
    assert my_nudges(client, house, house.bob) == []


def test_can_nudge_before_due(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    set_now(TUESDAY - timedelta(days=3))
    assert nudge(client, house, task["id"], house.bob).status_code == 201


def test_turn_without_due_date_can_be_nudged_any_time(client, house):
    task = create_task(client, house, assigned_user_ids=[house.alice.id, house.bob.id])
    assert nudge(client, house, task["id"], house.bob).status_code == 201


def test_two_person_turn_nudges_both(client, house, set_now):
    task = overdue_task(
        client,
        house,
        set_now,
        [house.alice.id, house.bob.id, house.carol.id],
        people_required=2,
    )
    response = nudge(client, house, task["id"], house.carol)
    assert sorted(n["to_user"]["id"] for n in response.json()) == sorted(
        [house.alice.id, house.bob.id]
    )


def test_responsible_person_nudges_their_partner_not_themselves(client, house, set_now):
    task = overdue_task(
        client,
        house,
        set_now,
        [house.alice.id, house.bob.id, house.carol.id],
        people_required=2,
    )
    response = nudge(client, house, task["id"], house.alice)
    assert [n["to_user"]["id"] for n in response.json()] == [house.bob.id]


def test_cannot_nudge_only_yourself(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    response = nudge(client, house, task["id"], house.alice)
    assert response.status_code == 400


def test_rate_limited_per_sender_per_turn(client, house, set_now):
    task = overdue_task(
        client, house, set_now, [house.alice.id, house.bob.id, house.carol.id]
    )
    assert nudge(client, house, task["id"], house.bob).status_code == 201

    # Bob again an hour later: too soon
    set_now(TUESDAY + timedelta(hours=2))
    response = nudge(client, house, task["id"], house.bob)
    assert response.status_code == 429
    assert "23 hours" in response.text
    assert response.headers["Retry-After"] == str(23 * 3600)

    # Carol can still nudge
    assert nudge(client, house, task["id"], house.carol).status_code == 201

    # Bob can again after 24 hours
    set_now(TUESDAY + timedelta(hours=25))
    assert nudge(client, house, task["id"], house.bob).status_code == 201
    assert len(my_nudges(client, house, house.alice)) == 3


def test_new_turn_resets_rate_limit(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    assert nudge(client, house, task["id"], house.bob).status_code == 201
    log(client, house, task["id"], house.alice)
    # Bob's turn now: Alice can nudge it straight away
    assert nudge(client, house, task["id"], house.alice).status_code == 201


def test_nudges_disappear_once_turn_is_done(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    nudge(client, house, task["id"], house.bob)
    assert len(my_nudges(client, house, house.alice)) == 1
    log(client, house, task["id"], house.alice)
    assert my_nudges(client, house, house.alice) == []


def test_cannot_nudge_finished_one_off_task(client, house):
    task = create_task(client, house, assigned_user_ids=[house.alice.id, house.bob.id])
    log(client, house, task["id"], house.alice)
    assert nudge(client, house, task["id"], house.bob).status_code == 409


def test_mark_seen(client, house, set_now):
    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    [sent] = nudge(client, house, task["id"], house.bob).json()

    # Only the person nudged can mark it seen
    url = f"{nudges_url(house)}/{sent['id']}/seen"
    assert client.post(url, headers=house.bob.headers).status_code == 404

    response = client.post(url, headers=house.alice.headers)
    assert response.status_code == 200
    assert response.json()["seen"] is True
    assert my_nudges(client, house, house.alice, unseen_only=True) == []
    assert len(my_nudges(client, house, house.alice)) == 1


def test_non_member_cannot_nudge(client, house, set_now):
    from tests.conftest import Member

    task = overdue_task(client, house, set_now, [house.alice.id, house.bob.id])
    outsider = Member(client, "Dave")
    assert nudge(client, house, task["id"], outsider).status_code == 403
