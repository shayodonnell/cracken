"""API tests for owed turns: covering for someone, and being paid back."""

from datetime import datetime, timedelta

from tests.test_turns import create_task, get_task, iso, log

TUESDAY = datetime(2026, 1, 6, 8, 0)


def weekly(client, house, rotation, people_required=1, **fields):
    return create_task(
        client,
        house,
        schedule_type="recurring",
        interval_days=7,
        people_required=people_required,
        assigned_user_ids=rotation,
        due_at=iso(TUESDAY),
        **fields,
    )


def turn(client, house, task_id):
    return get_task(client, house, task_id)["current_turn"]["responsible_user_ids"]


def debts(client, house, task_id):
    return [
        (d["owed_by_user_id"], d["owed_to_user_id"])
        for d in get_task(client, house, task_id)["owed_turns"]
    ]


def test_cover_creates_debt_and_debtor_takes_coverers_next_turn(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])

    # Alice's turn, Bob does it: Alice owes Bob.
    # The next turn is Bob's, so Alice takes it and the debt is paid at once.
    log(client, house, task["id"], house.bob)
    assert turn(client, house, task["id"]) == [a]
    assert debts(client, house, task["id"]) == []

    # Then the rotation carries on as normal
    log(client, house, task["id"], house.alice)
    assert turn(client, house, task["id"]) == [c]
    log(client, house, task["id"], house.carol)
    assert turn(client, house, task["id"]) == [a]


def test_logging_on_behalf_creates_no_debt(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    log(client, house, task["id"], house.bob, done_by_ids=[a])
    assert debts(client, house, task["id"]) == []
    assert turn(client, house, task["id"]) == [b]


def test_two_person_task_partial_cover(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    # Turns: [A, C], then [B, A], then [C, B]
    task = weekly(client, house, [a, c, b], people_required=2)
    assert turn(client, house, task["id"]) == [a, c]

    # Alice and Bob do it: Carol owes Bob
    log(client, house, task["id"], house.alice, done_by_ids=[a, b])
    assert debts(client, house, task["id"]) == []  # paid straight away...
    # ...because the next turn is [B, A], and Carol takes Bob's place
    assert sorted(turn(client, house, task["id"])) == sorted([c, a])


def test_debt_waits_when_debtor_already_on_turn(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    # Turns: [A, B], then [C, A], then [B, C]
    task = weekly(client, house, [a, b, c], people_required=2)

    # Carol covers Alice: Alice owes Carol
    log(client, house, task["id"], house.carol, done_by_ids=[b, c])
    # Next turn [C, A] has Alice on it already, so the debt waits
    assert sorted(turn(client, house, task["id"])) == sorted([c, a])
    assert debts(client, house, task["id"]) == [(a, c)]

    log(client, house, task["id"], house.carol, done_by_ids=[c, a])
    # Next turn [B, C]: Alice takes Carol's place
    assert sorted(turn(client, house, task["id"])) == sorted([b, a])
    assert debts(client, house, task["id"]) == []


def test_opposite_debt_cancels_instead_of_adding(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    # Rotation [A, C, B]: the turn after Alice's is Carol's, so debts to Bob wait
    task = weekly(client, house, [a, c, b])

    log(client, house, task["id"], house.bob)  # Alice's turn, Bob covers: A owes B
    assert debts(client, house, task["id"]) == [(a, b)]
    # Carol's turn: Alice covers Carol. Carol owes Alice. Next turn is Bob's -> Alice
    log(client, house, task["id"], house.alice)
    assert debts(client, house, task["id"]) == [(c, a)]
    assert turn(client, house, task["id"]) == [a]
    # Alice's swapped-in turn; Carol does it: Alice owes Carol, which cancels Carol owes Alice
    log(client, house, task["id"], house.carol)
    assert debts(client, house, task["id"]) == []


def test_one_off_task_creates_no_debt(client, house):
    a, b = house.alice.id, house.bob.id
    task = create_task(client, house, assigned_user_ids=[a, b])
    log(client, house, task["id"], house.bob)
    assert get_task(client, house, task["id"])["owed_turns"] == []


def test_debt_dropped_when_person_leaves_rotation(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, c, b])
    log(client, house, task["id"], house.bob)  # Alice owes Bob
    assert debts(client, house, task["id"]) == [(a, b)]

    # Bob is taken off the rotation
    client.put(
        f"{house.tasks_url}/{task['id']}/assignments",
        json={"assigned_user_ids": [a, c]},
        headers=house.alice.headers,
    )
    log(client, house, task["id"], house.carol)
    assert debts(client, house, task["id"]) == []


def test_swapped_turn_shows_in_logbook(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    log(client, house, task["id"], house.bob)  # Bob covers Alice
    log(client, house, task["id"], house.alice)  # Alice does Bob's turn
    entries = client.get(
        f"{house.completions_url}/tasks/{task['id']}",
        headers=house.alice.headers,
    ).json()
    latest = entries[0]
    assert [u["id"] for u in latest["responsible"]] == [a]
    assert [u["id"] for u in latest["done_by"]] == [a]
