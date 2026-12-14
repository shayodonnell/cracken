"""Turn and rotation logic for tasks.

The pure functions at the top do the arithmetic and touch no database,
so they are easy to test. The functions below them read and write turns.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.models.completion import Completion
from app.models.owed_turn import OwedTurn
from app.models.task import SCHEDULE_RECURRING, Task, task_assignments
from app.models.task_instance import INSTANCE_DONE, INSTANCE_OPEN, TaskInstance
from app.models.user import User

NextDueFrom = Literal["schedule", "completion"]


# --- Pure functions ---


def responsible_for_turn(
    rotation: list[int], start: int, people_required: int
) -> list[int]:
    """
    Who is responsible for a turn that starts at `start` in the rotation.

    Takes `people_required` users from `start` onwards, wrapping around
    to the beginning. If the rotation has fewer users than that, everyone
    in it is responsible.

    Example: rotation [A, B, C], start 2, 2 people -> [C, A]
    """
    if not rotation:
        return []
    count = min(people_required, len(rotation))
    return [rotation[(start + i) % len(rotation)] for i in range(count)]


def next_rotation_start(start: int, people_required: int, rotation_size: int) -> int:
    """Where the next turn starts: straight after the people on this one."""
    if rotation_size == 0:
        return 0
    return (start + people_required) % rotation_size


def next_due_date(
    due_at: datetime | None,
    interval_days: int,
    completed_at: datetime,
    next_due_from: NextDueFrom,
) -> datetime:
    """
    When the next turn of a recurring task is due.

    - "completion": interval_days after it was completed.
    - "schedule": keeps to the original schedule. Steps forward from the
      old due date until the result is after the completion time, so a
      task done three weeks late is next due on its next scheduled day,
      not on a date that has already passed.

    If the turn had no due date, there is no schedule to keep to,
    so "completion" is used.
    """
    step = timedelta(days=interval_days)

    if next_due_from == "completion" or due_at is None:
        return completed_at + step

    next_due = due_at + step
    if next_due <= completed_at:
        # Jump forward a whole number of steps, to the first date after completed_at
        steps_behind = (completed_at - next_due) // step + 1
        next_due += steps_behind * step
    return next_due


def pair_covers(
    responsible: Sequence[int], done_by: Sequence[int]
) -> list[tuple[int, int]]:
    """
    Pair up who was covered for with who covered, as (owed_by, owed_to).

    Covered = responsible but didn't do it. Coverers = did it but weren't
    responsible. They are paired in the order given; anyone left over
    on either side is not paired (an extra helper isn't owed a turn, and
    one coverer only does one person's share).

    Example: responsible [A, C], done by [A, B] -> [(C, B)]
    """
    responsible = list(dict.fromkeys(responsible))
    done_by = list(dict.fromkeys(done_by))
    covered = [user_id for user_id in responsible if user_id not in done_by]
    coverers = [user_id for user_id in done_by if user_id not in responsible]
    # Lists can differ in length on purpose: extras are left unpaired
    return list(zip(covered, coverers, strict=False))


def apply_owed_turns(
    responsible: Sequence[int],
    debts: Sequence[tuple[int, int]],
) -> tuple[list[int], list[int]]:
    """
    Swap people owed a turn for the people who owe them.

    Args:
        responsible: Who the rotation puts on the turn
        debts: (owed_by, owed_to) pairs, oldest first

    Returns:
        The people on the turn after swaps, and the indexes of the
        debts that were paid (so they can be deleted).

    A debt is paid when the person owed is on the turn and the person
    who owes isn't. Each place on the turn is swapped at most once,
    so someone swapped in is never swapped out again.

    Example: responsible [B, A], debts [(C, B)] -> ([C, A], [0])
    """
    turn = list(responsible)
    swapped = [False] * len(turn)
    paid = []
    for index, (owed_by, owed_to) in enumerate(debts):
        if owed_to not in turn or owed_by in turn:
            continue
        place = turn.index(owed_to)
        if swapped[place]:
            continue
        turn[place] = owed_by
        swapped[place] = True
        paid.append(index)
    return turn, paid


def start_after_removal(start: int, removed_index: int, new_size: int) -> int:
    """
    Where a turn starts once someone is taken out of the rotation.

    People after the removed one shift down a place, so a start after them
    moves back by one. A start on them now points at the next person.

    Example: rotation [A, B, C], start 2 (C), B removed -> start 1 (still C)
    """
    if new_size == 0:
        return 0
    if removed_index < start:
        start -= 1
    return start % new_size


def replacement_for(
    rotation: Sequence[int], leaving: int, on_turn: Sequence[int]
) -> int | None:
    """
    Who takes over a leaving person's place on a turn.

    The next person after them in the rotation (wrapping around) who
    isn't already on the turn. None if there is nobody left to take it.
    If they aren't in the rotation, look from the top of it.

    Example: rotation [A, B, C], B leaving, turn [B] -> C
    """
    rotation = list(rotation)
    first = rotation.index(leaving) + 1 if leaving in rotation else 0
    for i in range(len(rotation)):
        user_id = rotation[(first + i) % len(rotation)]
        if user_id != leaving and user_id not in on_turn:
            return user_id
    return None


# --- Database functions ---


def remove_from_rotations(db: Session, group_id: int, user_id: int) -> None:
    """
    Take someone out of every rotation in a group, e.g. when they leave it.

    For each task they were in:
    - they are removed from the rotation, and everyone after them moves up
    - if they are on the open turn, the next person takes their place
    - any turns owed to or by them on that task are dropped

    Does not commit.
    """
    tasks = (
        db.query(Task)
        .filter(Task.group_id == group_id)
        .filter(
            (Task.assigned_users.any(User.id == user_id))
            | (
                Task.instances.any(
                    (TaskInstance.status == INSTANCE_OPEN)
                    & TaskInstance.assignees.any(User.id == user_id)
                )
            )
        )
        .all()
    )
    for task in tasks:
        _remove_from_task(db, task, user_id)
    db.flush()


def _remove_from_task(db: Session, task: Task, user_id: int) -> None:
    old_rotation = [user.id for user in task.assigned_users]
    new_rotation = [uid for uid in old_rotation if uid != user_id]

    if user_id in old_rotation:
        removed_index = old_rotation.index(user_id)
        db.execute(
            delete(task_assignments).where(
                task_assignments.c.task_id == task.id,
                task_assignments.c.user_id == user_id,
            )
        )
        # Close the gap one row at a time, lowest first: positions are unique
        # per task and Postgres checks that row by row.
        positions = db.execute(
            select(task_assignments.c.user_id)
            .where(task_assignments.c.task_id == task.id)
            .where(task_assignments.c.position > removed_index)
            .order_by(task_assignments.c.position)
        ).scalars()
        for position, uid in enumerate(list(positions), start=removed_index):
            db.execute(
                update(task_assignments)
                .where(
                    task_assignments.c.task_id == task.id,
                    task_assignments.c.user_id == uid,
                )
                .values(position=position)
            )
    else:
        removed_index = None

    instance = (
        db.query(TaskInstance)
        .filter(TaskInstance.task_id == task.id, TaskInstance.status == INSTANCE_OPEN)
        .first()
    )
    if instance is not None:
        if removed_index is not None:
            instance.rotation_start = start_after_removal(
                instance.rotation_start, removed_index, len(new_rotation)
            )
        on_turn = [user.id for user in instance.assignees]
        if user_id in on_turn:
            replacement = replacement_for(old_rotation, user_id, on_turn)
            instance.assignees = [
                user for user in instance.assignees if user.id != user_id
            ]
            if replacement is not None:
                instance.assignees.append(db.get(User, replacement))

    db.query(OwedTurn).filter(
        OwedTurn.task_id == task.id,
        (OwedTurn.owed_by_id == user_id) | (OwedTurn.owed_to_id == user_id),
    ).delete(synchronize_session="fetch")
    db.expire(task)


def open_turn(
    db: Session,
    task: Task,
    rotation: list[int],
    rotation_start: int,
    due_at: datetime | None,
) -> TaskInstance:
    """
    Create a new open turn for a task, starting at `rotation_start`.

    Turns owed on the task are paid back here: see apply_owed_turns.
    """
    user_ids = responsible_for_turn(rotation, rotation_start, task.people_required)
    user_ids = settle_owed_turns(db, task, rotation, user_ids)
    users = db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else []

    instance = TaskInstance(
        task_id=task.id,
        due_at=due_at,
        rotation_start=rotation_start,
        assignees=users,
    )
    db.add(instance)
    return instance


def settle_owed_turns(
    db: Session,
    task: Task,
    rotation: list[int],
    responsible: list[int],
) -> list[int]:
    """
    Apply a task's owed turns to the people about to be put on a turn.

    Deletes the debts that are paid, and any debt involving someone who
    is no longer in the rotation. Returns who is on the turn after swaps.
    """
    debts = (
        db.query(OwedTurn)
        .filter(OwedTurn.task_id == task.id)
        .order_by(OwedTurn.created_at, OwedTurn.id)
        .all()
    )
    in_rotation = set(rotation)
    live = []
    for debt in debts:
        if debt.owed_by_id in in_rotation and debt.owed_to_id in in_rotation:
            live.append(debt)
        else:
            db.delete(debt)

    turn, paid = apply_owed_turns(
        responsible, [(d.owed_by_id, d.owed_to_id) for d in live]
    )
    for index in paid:
        db.delete(live[index])
    return turn


def record_owed_turn(db: Session, task: Task, owed_by_id: int, owed_to_id: int) -> None:
    """
    Record that owed_by owes owed_to a turn.

    If owed_to already owes owed_by a turn, the two cancel out: that
    older debt is deleted instead of adding a new one.
    """
    opposite = (
        db.query(OwedTurn)
        .filter(
            OwedTurn.task_id == task.id,
            OwedTurn.owed_by_id == owed_to_id,
            OwedTurn.owed_to_id == owed_by_id,
        )
        .order_by(OwedTurn.created_at, OwedTurn.id)
        .first()
    )
    if opposite is not None:
        db.delete(opposite)
    else:
        db.add(
            OwedTurn(
                task_id=task.id,
                owed_by_id=owed_by_id,
                owed_to_id=owed_to_id,
                created_at=clock.utcnow(),
            )
        )


def complete_turn(
    db: Session,
    task: Task,
    instance: TaskInstance,
    logged_by_id: int,
    done_by_ids: list[int],
    next_due_from: NextDueFrom = "schedule",
) -> Completion:
    """
    Log a turn as done, and open the next turn if the task is recurring.

    Args:
        task: The task (must be the instance's task)
        instance: The open turn being completed
        logged_by_id: Who is logging it
        done_by_ids: Who actually did it
        next_due_from: How to work out the next due date (recurring tasks only)
    """
    now = clock.utcnow()

    instance.status = INSTANCE_DONE
    instance.completed_at = now

    completion = Completion(
        task_id=task.id,
        instance_id=instance.id,
        group_id=task.group_id,
        logged_by_id=logged_by_id,
        completed_at=now,
        done_by=db.query(User).filter(User.id.in_(done_by_ids)).all(),
    )
    db.add(completion)

    # Close this turn in the database before opening the next one:
    # only one open turn per task is allowed.
    db.flush()

    if task.schedule_type == SCHEDULE_RECURRING:
        rotation = [user.id for user in task.assigned_users]

        # Whoever covered is owed a turn by whoever they covered for
        responsible = sorted(
            (user.id for user in instance.assignees),
            key=lambda user_id: (
                rotation.index(user_id) if user_id in rotation else len(rotation)
            ),
        )
        for owed_by_id, owed_to_id in pair_covers(responsible, done_by_ids):
            record_owed_turn(db, task, owed_by_id, owed_to_id)
        db.flush()

        open_turn(
            db,
            task,
            rotation,
            rotation_start=next_rotation_start(
                instance.rotation_start, task.people_required, len(rotation)
            ),
            due_at=next_due_date(
                instance.due_at, task.interval_days, now, next_due_from
            ),
        )

    return completion
