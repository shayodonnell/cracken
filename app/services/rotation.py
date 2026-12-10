"""Turn and rotation logic for tasks.

The pure functions at the top do the arithmetic and touch no database,
so they are easy to test. The functions below them read and write turns.
"""

from datetime import datetime, timedelta
from typing import List, Literal, Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.models.completion import Completion
from app.models.task import Task, SCHEDULE_RECURRING
from app.models.task_instance import TaskInstance, INSTANCE_DONE
from app.models.user import User

NextDueFrom = Literal["schedule", "completion"]


# --- Pure functions ---

def responsible_for_turn(rotation: List[int], start: int, people_required: int) -> List[int]:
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
    due_at: Optional[datetime],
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


# --- Database functions ---

def open_turn(
    db: Session,
    task: Task,
    rotation: List[int],
    rotation_start: int,
    due_at: Optional[datetime],
) -> TaskInstance:
    """Create a new open turn for a task, starting at `rotation_start`."""
    user_ids = responsible_for_turn(rotation, rotation_start, task.people_required)
    users = db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else []

    instance = TaskInstance(
        task_id=task.id,
        due_at=due_at,
        rotation_start=rotation_start,
        assignees=users,
    )
    db.add(instance)
    return instance


def complete_turn(
    db: Session,
    task: Task,
    instance: TaskInstance,
    logged_by_id: int,
    done_by_ids: List[int],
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
        open_turn(
            db,
            task,
            rotation,
            rotation_start=next_rotation_start(
                instance.rotation_start, task.people_required, len(rotation)
            ),
            due_at=next_due_date(instance.due_at, task.interval_days, now, next_due_from),
        )

    return completion
