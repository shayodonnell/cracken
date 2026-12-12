"""API tests for task turns, logging completions, and the logbook."""

from datetime import datetime, timedelta

TUESDAY = datetime(2026, 1, 6, 8, 0)
WEEK = timedelta(days=7)


def iso(when: datetime) -> str:
    return when.isoformat()


def create_task(client, house, **fields):
    body = {"name": "Bins", **fields}
    response = client.post(house.tasks_url, json=body, headers=house.alice.headers)
    assert response.status_code == 201, response.text
    return response.json()


def log(client, house, task_id, member, **body):
    return client.post(
        f"{house.completions_url}/{task_id}", json=body or None, headers=member.headers
    )


def get_task(client, house, task_id):
    return client.get(
        f"{house.tasks_url}/{task_id}", headers=house.alice.headers
    ).json()


# --- Creating tasks ---


def test_recurring_task_requires_due_date(client, house):
    response = client.post(
        house.tasks_url,
        json={
            "name": "Bins",
            "schedule_type": "recurring",
            "interval_days": 7,
        },
        headers=house.alice.headers,
    )
    assert response.status_code == 422
    assert "due_at is required" in response.text


def test_new_task_opens_first_turn(client, house, set_now):
    set_now(TUESDAY - timedelta(days=1))
    rotation = [house.carol.id, house.alice.id, house.bob.id]
    task = create_task(
        client,
        house,
        schedule_type="recurring",
        interval_days=7,
        people_required=2,
        assigned_user_ids=rotation,
        due_at=iso(TUESDAY),
    )
    turn = task["current_turn"]
    assert turn["responsible_user_ids"] == [house.carol.id, house.alice.id]
    assert turn["due_at"] == iso(TUESDAY)
    assert turn["is_overdue"] is False


def test_timezone_aware_due_date_is_stored_as_utc(client, house):
    task = create_task(client, house, due_at="2026-01-06T09:00:00+01:00")
    assert task["current_turn"]["due_at"] == "2026-01-06T08:00:00"


def test_overdue_once_due_date_passes(client, house, set_now):
    task = create_task(client, house, due_at=iso(TUESDAY))
    set_now(TUESDAY + timedelta(hours=1))
    assert get_task(client, house, task["id"])["current_turn"]["is_overdue"] is True


def test_one_off_task_without_due_date_is_never_overdue(client, house):
    task = create_task(client, house)
    assert task["current_turn"]["due_at"] is None
    assert task["current_turn"]["is_overdue"] is False


# --- Rotation ---


def test_two_person_rotation_over_three_people(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = create_task(
        client,
        house,
        schedule_type="recurring",
        interval_days=7,
        people_required=2,
        assigned_user_ids=[a, b, c],
        due_at=iso(TUESDAY),
    )

    seen = []
    for week in range(4):
        turn = get_task(client, house, task["id"])["current_turn"]
        seen.append((sorted(turn["responsible_user_ids"]), turn["due_at"]))
        set_now(TUESDAY + week * WEEK - timedelta(hours=1))  # done on time
        assert log(client, house, task["id"], house.alice).status_code == 201

    assert seen == [
        (sorted([a, b]), iso(TUESDAY)),
        (sorted([c, a]), iso(TUESDAY + WEEK)),
        (sorted([b, c]), iso(TUESDAY + 2 * WEEK)),
        (sorted([a, b]), iso(TUESDAY + 3 * WEEK)),
    ]


def test_late_completion_keeps_schedule_by_default(client, house, set_now):
    task = create_task(
        client, house, schedule_type="recurring", interval_days=7, due_at=iso(TUESDAY)
    )
    set_now(TUESDAY + timedelta(days=2))
    log(client, house, task["id"], house.alice)
    assert get_task(client, house, task["id"])["current_turn"]["due_at"] == iso(
        TUESDAY + WEEK
    )


def test_late_completion_can_count_from_completion(client, house, set_now):
    task = create_task(
        client, house, schedule_type="recurring", interval_days=7, due_at=iso(TUESDAY)
    )
    done = TUESDAY + timedelta(days=2)
    set_now(done)
    log(client, house, task["id"], house.alice, next_due_from="completion")
    assert get_task(client, house, task["id"])["current_turn"]["due_at"] == iso(
        done + WEEK
    )


def test_rotation_order_change_applies_from_next_turn(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = create_task(
        client,
        house,
        schedule_type="recurring",
        interval_days=7,
        assigned_user_ids=[a, b, c],
        due_at=iso(TUESDAY),
    )
    client.put(
        f"{house.tasks_url}/{task['id']}/assignments",
        json={"assigned_user_ids": [c, b, a]},
        headers=house.alice.headers,
    )
    # Current turn is unchanged
    assert get_task(client, house, task["id"])["current_turn"][
        "responsible_user_ids"
    ] == [a]
    log(client, house, task["id"], house.alice)
    # Next turn is position 1 of the new order
    assert get_task(client, house, task["id"])["current_turn"][
        "responsible_user_ids"
    ] == [b]


# --- One-off tasks and the to-do list ---


def test_one_off_task_leaves_todo_list_when_done(client, house):
    task = create_task(client, house, name="Fix tap")
    other = create_task(client, house, name="Hoover")

    assert log(client, house, task["id"], house.alice).status_code == 201

    assert get_task(client, house, task["id"])["current_turn"] is None
    todo = client.get(
        house.tasks_url, params={"open_only": True}, headers=house.alice.headers
    ).json()
    assert [t["id"] for t in todo] == [other["id"]]
    # Still listed without the filter
    everything = client.get(house.tasks_url, headers=house.alice.headers).json()
    assert {t["id"] for t in everything} == {task["id"], other["id"]}


def test_cannot_complete_finished_one_off_task_again(client, house):
    task = create_task(client, house)
    log(client, house, task["id"], house.alice)
    response = log(client, house, task["id"], house.bob)
    assert response.status_code == 409


def test_filter_tasks_by_whose_turn_it_is(client, house):
    mine = create_task(client, house, name="Bins", assigned_user_ids=[house.bob.id])
    create_task(client, house, name="Hoover", assigned_user_ids=[house.carol.id])
    tasks = client.get(
        house.tasks_url,
        params={"responsible_user_id": house.bob.id},
        headers=house.alice.headers,
    ).json()
    assert [t["id"] for t in tasks] == [mine["id"]]


def test_deleting_task_removes_its_open_turn(client, house):
    task = create_task(client, house)
    response = client.delete(
        f"{house.tasks_url}/{task['id']}", headers=house.alice.headers
    )
    assert response.status_code == 204
    tasks = client.get(
        house.tasks_url, params={"include_inactive": True}, headers=house.alice.headers
    ).json()
    assert tasks[0]["current_turn"] is None
    assert log(client, house, task["id"], house.alice).status_code == 400


# --- Who did it, who logged it ---


def test_logging_your_own_turn(client, house):
    task = create_task(client, house, assigned_user_ids=[house.alice.id])
    completion = log(client, house, task["id"], house.alice).json()
    assert completion["logged_by_id"] == house.alice.id
    assert completion["done_by_ids"] == [house.alice.id]


def test_logging_on_behalf_of_responsible_housemate(client, house):
    task = create_task(client, house, assigned_user_ids=[house.alice.id])
    response = log(client, house, task["id"], house.bob, done_by_ids=[house.alice.id])
    assert response.status_code == 201

    entry = client.get(house.completions_url, headers=house.alice.headers).json()[0]
    assert entry["logged_by"]["id"] == house.bob.id
    assert [u["id"] for u in entry["done_by"]] == [house.alice.id]
    assert [u["id"] for u in entry["responsible"]] == [house.alice.id]


def test_covering_for_someone_else(client, house):
    task = create_task(client, house, assigned_user_ids=[house.alice.id])
    log(client, house, task["id"], house.bob)

    entry = client.get(house.completions_url, headers=house.alice.headers).json()[0]
    assert entry["task_name"] == "Bins"
    assert [u["id"] for u in entry["done_by"]] == [house.bob.id]
    assert [u["id"] for u in entry["responsible"]] == [house.alice.id]


def test_done_by_must_be_group_members(client, house):
    task = create_task(client, house)
    response = log(client, house, task["id"], house.alice, done_by_ids=[999999])
    assert response.status_code == 400


def test_done_by_cannot_be_empty(client, house):
    task = create_task(client, house)
    response = log(client, house, task["id"], house.alice, done_by_ids=[])
    assert response.status_code == 422


def test_logbook_filter_by_who_did_it(client, house):
    bins = create_task(client, house, name="Bins")
    hoover = create_task(client, house, name="Hoover")
    log(
        client,
        house,
        bins["id"],
        house.bob,
        done_by_ids=[house.alice.id, house.carol.id],
    )
    log(client, house, hoover["id"], house.bob)

    entries = client.get(
        house.completions_url,
        params={"user_id": house.carol.id},
        headers=house.alice.headers,
    ).json()
    assert [e["task_id"] for e in entries] == [bins["id"]]


def test_task_history_most_recent_first(client, house, set_now):
    task = create_task(
        client, house, schedule_type="recurring", interval_days=7, due_at=iso(TUESDAY)
    )
    for day, member in ((0, house.alice), (7, house.bob)):
        set_now(TUESDAY + timedelta(days=day))
        log(client, house, task["id"], member)

    history = client.get(
        f"{house.completions_url}/tasks/{task['id']}", headers=house.alice.headers
    ).json()
    assert [e["logged_by"]["id"] for e in history] == [house.bob.id, house.alice.id]
