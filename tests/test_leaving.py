"""Tests for taking people out of rotations when they leave or are removed."""

from datetime import timedelta

from app.services.rotation import replacement_for, start_after_removal
from tests.test_swaps import TUESDAY, debts, turn, weekly
from tests.test_turns import create_task, get_task, log


def leave(client, house, member):
    response = client.delete(
        f"/api/v1/groups/{house.group_id}/leave", headers=member.headers
    )
    assert response.status_code == 204, response.text


def remove(client, house, member):
    response = client.delete(
        f"/api/v1/groups/{house.group_id}/members/{member.id}",
        headers=house.alice.headers,
    )
    assert response.status_code == 204, response.text


def rotation(client, house, task_id):
    return get_task(client, house, task_id)["assigned_user_ids"]


# --- Pure functions ---


def test_start_after_removal():
    # [A, B, C], start on C
    assert start_after_removal(2, removed_index=1, new_size=2) == 1  # B goes
    assert start_after_removal(2, removed_index=2, new_size=2) == 0  # C goes, wraps
    assert start_after_removal(0, removed_index=1, new_size=2) == 0  # after start
    assert start_after_removal(0, removed_index=0, new_size=0) == 0  # empty


def test_replacement_for():
    assert replacement_for([1, 2, 3], 2, [2]) == 3
    assert replacement_for([1, 2, 3], 3, [3]) == 1  # wraps
    assert replacement_for([1, 2, 3], 2, [2, 3]) == 1  # skips who's on it
    assert replacement_for([1, 2], 2, [1, 2]) is None  # nobody left
    assert replacement_for([1, 2], 9, [9]) == 1  # not in rotation


# --- Leaving ---


def test_leaving_drops_member_from_every_rotation(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    bins = weekly(client, house, [a, b, c])
    dishes = weekly(client, house, [c, b])
    hoover = weekly(client, house, [a, c])

    leave(client, house, house.bob)

    assert rotation(client, house, bins["id"]) == [a, c]
    assert rotation(client, house, dishes["id"]) == [c]
    assert rotation(client, house, hoover["id"]) == [a, c]


def test_leavers_open_turn_moves_to_next_person(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    log(client, house, task["id"], house.alice)
    assert turn(client, house, task["id"]) == [b]

    leave(client, house, house.bob)

    assert turn(client, house, task["id"]) == [c]
    # And the rotation carries on from Carol
    log(client, house, task["id"], house.carol)
    assert turn(client, house, task["id"]) == [a]
    log(client, house, task["id"], house.alice)
    assert turn(client, house, task["id"]) == [c]


def test_leaving_last_in_rotation_wraps_turn_to_first(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, c, b])
    log(client, house, task["id"], house.alice)
    log(client, house, task["id"], house.carol)
    assert turn(client, house, task["id"]) == [b]

    leave(client, house, house.bob)

    assert turn(client, house, task["id"]) == [a]
    log(client, house, task["id"], house.alice)
    assert turn(client, house, task["id"]) == [c]


def test_leaving_someone_else_turn_keeps_rotation_in_step(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    log(client, house, task["id"], house.alice)
    log(client, house, task["id"], house.bob)
    assert turn(client, house, task["id"]) == [c]

    # Bob is before Carol in the rotation; Carol's turn is untouched
    leave(client, house, house.bob)

    assert turn(client, house, task["id"]) == [c]
    log(client, house, task["id"], house.carol)
    assert turn(client, house, task["id"]) == [a]


def test_two_person_turn_fills_leavers_place(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c], people_required=2)
    assert sorted(turn(client, house, task["id"])) == sorted([a, b])

    leave(client, house, house.bob)

    assert sorted(turn(client, house, task["id"])) == sorted([a, c])


def test_leaving_drops_their_owed_turns(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    # Turns: [A, B], then [C, A]
    task = weekly(client, house, [a, b, c], people_required=2)
    # Bob and Carol do it: Alice owes Carol, and it waits (Alice is on next)
    log(client, house, task["id"], house.bob, done_by_ids=[b, c])
    assert debts(client, house, task["id"]) == [(a, c)]

    leave(client, house, house.carol)

    assert debts(client, house, task["id"]) == []


def test_one_off_turn_moves_to_next_person(client, house):
    b, c = house.bob.id, house.carol.id
    task = create_task(client, house, assigned_user_ids=[b, c])
    assert turn(client, house, task["id"]) == [b]

    leave(client, house, house.bob)

    assert turn(client, house, task["id"]) == [c]
    assert rotation(client, house, task["id"]) == [c]


def test_last_person_leaving_rotation_leaves_turn_unassigned(client, house, set_now):
    b = house.bob.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [b])

    leave(client, house, house.bob)

    assert rotation(client, house, task["id"]) == []
    assert turn(client, house, task["id"]) == []


def test_admin_leaving_is_taken_out_of_rotations(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])

    leave(client, house, house.alice)

    # Bob is now admin, so read the task as him
    task = client.get(
        f"{house.tasks_url}/{task['id']}", headers=house.bob.headers
    ).json()
    assert task["assigned_user_ids"] == [b, c]
    assert task["current_turn"]["responsible_user_ids"] == [b]


# --- Being removed ---


def test_removed_member_dropped_and_turn_moves_on(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    bins = weekly(client, house, [b, c, a])
    dishes = weekly(client, house, [a, b])

    remove(client, house, house.bob)

    assert rotation(client, house, bins["id"]) == [c, a]
    assert turn(client, house, bins["id"]) == [c]
    assert rotation(client, house, dishes["id"]) == [a]
    assert turn(client, house, dishes["id"]) == [a]


def test_other_groups_rotations_untouched(client, house, set_now):
    b = house.bob.id
    set_now(TUESDAY - timedelta(days=1))
    other = client.post(
        "/api/v1/groups", json={"name": "Flat"}, headers=house.bob.headers
    ).json()
    response = client.post(
        f"/api/v1/groups/{other['id']}/tasks",
        json={"name": "Bins", "assigned_user_ids": [b]},
        headers=house.bob.headers,
    )
    assert response.status_code == 201, response.text
    other_task = response.json()

    leave(client, house, house.bob)

    task = client.get(
        f"/api/v1/groups/{other['id']}/tasks/{other_task['id']}",
        headers=house.bob.headers,
    ).json()
    assert task["assigned_user_ids"] == [b]
    assert task["current_turn"]["responsible_user_ids"] == [b]
