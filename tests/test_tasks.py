"""API tests for task settings: schedule, people per turn, and rotation order."""

import pytest


def create(client, house, **fields):
    return client.post(
        house.tasks_url, json={"name": "Bins", **fields}, headers=house.alice.headers
    )


def test_defaults_to_one_off_task_for_everyone(client, house):
    task = create(client, house).json()
    assert task["schedule_type"] == "one_off"
    assert task["interval_days"] is None
    assert task["people_required"] == 1
    assert set(task["assigned_user_ids"]) == {
        house.alice.id,
        house.bob.id,
        house.carol.id,
    }


def test_assigned_order_is_rotation_order(client, house):
    order = [house.carol.id, house.alice.id, house.bob.id]
    task = create(client, house, assigned_user_ids=order).json()
    assert task["assigned_user_ids"] == order
    fetched = client.get(
        f"{house.tasks_url}/{task['id']}", headers=house.alice.headers
    ).json()
    assert fetched["assigned_user_ids"] == order


@pytest.mark.parametrize(
    "fields, status",
    [
        (
            {"schedule_type": "recurring", "due_at": "2026-01-06T08:00:00"},
            422,
        ),  # no interval
        ({"interval_days": 7}, 422),  # one-off with interval
        ({"people_required": 0}, 422),
        ({"people_required": 4}, 400),  # only 3 members
        ({"assigned_user_ids": []}, 400),  # nobody responsible
    ],
)
def test_invalid_tasks_rejected(client, house, fields, status):
    assert create(client, house, **fields).status_code == status


def test_duplicate_assignees_rejected(client, house):
    response = create(client, house, assigned_user_ids=[house.alice.id, house.alice.id])
    assert response.status_code == 422


def test_non_member_assignee_rejected(client, house):
    assert create(client, house, assigned_user_ids=[999999]).status_code == 400


def test_reassign_needs_enough_people(client, house):
    task = create(client, house, people_required=2).json()
    response = client.put(
        f"{house.tasks_url}/{task['id']}/assignments",
        json={"assigned_user_ids": [house.alice.id]},
        headers=house.alice.headers,
    )
    assert response.status_code == 400


class TestUpdate:
    @pytest.fixture
    def task(self, client, house):
        return create(
            client,
            house,
            schedule_type="recurring",
            interval_days=7,
            due_at="2026-01-06T08:00:00",
        ).json()

    def patch(self, client, house, task, **fields):
        return client.patch(
            f"{house.tasks_url}/{task['id']}", json=fields, headers=house.alice.headers
        )

    def test_change_interval(self, client, house, task):
        assert (
            self.patch(client, house, task, interval_days=14).json()["interval_days"]
            == 14
        )

    def test_switch_to_one_off_clears_interval(self, client, house, task):
        updated = self.patch(client, house, task, schedule_type="one_off").json()
        assert updated["schedule_type"] == "one_off"
        assert updated["interval_days"] is None

    def test_switch_to_recurring_needs_interval(self, client, house):
        task = create(client, house).json()
        assert (
            self.patch(client, house, task, schedule_type="recurring").status_code
            == 422
        )

    def test_people_required_cannot_exceed_rotation(self, client, house, task):
        assert self.patch(client, house, task, people_required=4).status_code == 400

    def test_null_not_allowed_for_required_fields(self, client, house, task):
        assert self.patch(client, house, task, people_required=None).status_code == 422
        assert self.patch(client, house, task, name=None).status_code == 422
