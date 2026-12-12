"""Unit tests for the rotation arithmetic (no database involved)."""

from datetime import datetime, timedelta

from app.services.rotation import (
    apply_owed_turns,
    next_due_date,
    next_rotation_start,
    pair_covers,
    responsible_for_turn,
)

A, B, C, D = 1, 2, 3, 4
TUESDAY = datetime(2026, 1, 6, 8, 0)
WEEK = timedelta(days=7)


class TestResponsibleForTurn:
    def test_one_person_per_turn(self):
        assert responsible_for_turn([A, B, C], 0, 1) == [A]
        assert responsible_for_turn([A, B, C], 2, 1) == [C]

    def test_two_people_wraps_around(self):
        assert responsible_for_turn([A, B, C], 2, 2) == [C, A]

    def test_more_people_needed_than_in_rotation(self):
        assert responsible_for_turn([A, B], 0, 3) == [A, B]

    def test_empty_rotation(self):
        assert responsible_for_turn([], 0, 1) == []


class TestNextRotationStart:
    def test_moves_past_this_turns_people(self):
        assert next_rotation_start(0, 2, 3) == 2
        assert next_rotation_start(2, 2, 3) == 1

    def test_two_person_rotation_over_three_people(self):
        # Alice+Bob, then Carol+Alice, then Bob+Carol, then back to Alice+Bob
        start, turns = 0, []
        for _ in range(4):
            turns.append(responsible_for_turn([A, B, C], start, 2))
            start = next_rotation_start(start, 2, 3)
        assert turns == [[A, B], [C, A], [B, C], [A, B]]

    def test_empty_rotation(self):
        assert next_rotation_start(0, 1, 0) == 0


class TestNextDueDate:
    def test_from_completion(self):
        done = TUESDAY + timedelta(days=2)
        assert next_due_date(TUESDAY, 7, done, "completion") == done + WEEK

    def test_schedule_done_early(self):
        done = TUESDAY - timedelta(days=1)
        assert next_due_date(TUESDAY, 7, done, "schedule") == TUESDAY + WEEK

    def test_schedule_done_a_bit_late(self):
        done = TUESDAY + timedelta(days=2)
        assert next_due_date(TUESDAY, 7, done, "schedule") == TUESDAY + WEEK

    def test_schedule_done_weeks_late_skips_to_next_future_date(self):
        done = TUESDAY + timedelta(days=17)
        assert next_due_date(TUESDAY, 7, done, "schedule") == TUESDAY + 3 * WEEK

    def test_schedule_done_exactly_on_next_due_date_moves_one_more_step(self):
        done = TUESDAY + WEEK
        assert next_due_date(TUESDAY, 7, done, "schedule") == TUESDAY + 2 * WEEK

    def test_no_previous_due_date_counts_from_completion(self):
        done = TUESDAY
        assert next_due_date(None, 7, done, "schedule") == done + WEEK


class TestPairCovers:
    def test_no_cover(self):
        assert pair_covers([A], [A]) == []

    def test_logged_on_behalf_is_not_a_cover(self):
        assert pair_covers([A, B], [B, A]) == []

    def test_one_person_covers(self):
        assert pair_covers([C], [B]) == [(C, B)]

    def test_one_of_two_covered(self):
        assert pair_covers([A, C], [A, B]) == [(C, B)]

    def test_extra_helper_is_not_owed(self):
        assert pair_covers([A], [A, B]) == []

    def test_one_coverer_for_two_people_pairs_once(self):
        assert pair_covers([A, C], [B]) == [(A, B)]

    def test_duplicates_ignored(self):
        assert pair_covers([C], [B, B]) == [(C, B)]


class TestApplyOwedTurns:
    def test_no_debts(self):
        assert apply_owed_turns([A, B], []) == ([A, B], [])

    def test_debtor_takes_place_of_person_owed(self):
        assert apply_owed_turns([B, A], [(C, B)]) == ([C, A], [0])

    def test_person_owed_not_on_turn(self):
        assert apply_owed_turns([A], [(C, B)]) == ([A], [])

    def test_debtor_already_on_turn_waits(self):
        assert apply_owed_turns([C, B], [(C, B)]) == ([C, B], [])

    def test_oldest_debt_paid_first(self):
        # Both C and D owe B: only one place, so the older debt (C) is paid
        assert apply_owed_turns([B], [(C, B), (D, B)]) == ([C], [0])

    def test_two_debts_on_one_turn(self):
        assert apply_owed_turns([A, B], [(C, A), (D, B)]) == ([C, D], [0, 1])

    def test_swapped_in_person_is_not_swapped_out(self):
        # B is swapped in for A; B's own debt to C can't move B off again
        assert apply_owed_turns([A], [(B, A), (C, B)]) == ([B], [0])


class TestNudgeRules:
    def test_cooldown(self):
        from app.services.nudges import cooldown_remaining

        assert cooldown_remaining(None, TUESDAY) is None
        assert cooldown_remaining(TUESDAY, TUESDAY + timedelta(hours=1)) == timedelta(
            hours=23
        )
        assert cooldown_remaining(TUESDAY, TUESDAY + timedelta(hours=24)) is None
