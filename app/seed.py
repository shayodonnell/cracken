"""Demo data for development and app work.

    python -m app.seed           # create the demo group (once)
    python -m app.seed --reset   # delete it and create it again

Creates a household of four people with a mix of tasks: recurring and
one-off, one and two people per turn, some overdue, a turn that was
covered (so someone owes a turn) and a nudge. Sign in as any of them
with an email code: in development the code is printed in the API's log.

Refuses to run when ENVIRONMENT=production.
"""

import argparse
import sys
from datetime import datetime, timedelta

from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from app import models  # noqa: F401  (registers every model with SQLAlchemy)
from app.api.v1.tasks import write_assignments
from app.config import settings
from app.core import clock
from app.models.completion import Completion
from app.models.group import Group, group_members
from app.models.nudge import Nudge
from app.models.task import SCHEDULE_ONE_OFF, SCHEDULE_RECURRING, Task
from app.models.user import User
from app.services.rotation import complete_turn, open_turn

DEMO_INVITE_CODE = "DEMO1234"
DEMO_GROUP_NAME = "Demo House"
# .example is reserved (RFC 2606), so these can never be real addresses
DEMO_EMAIL_DOMAIN = "demo.example"
# (name, role); the first is the group admin
DEMO_PEOPLE = [
    ("Alex", "admin"),
    ("Sam", "member"),
    ("Jordan", "member"),
    ("Riley", "member"),
]


class DemoExistsError(Exception):
    """The demo group is already there (use reset=True to recreate it)."""


def demo_email(name: str) -> str:
    return f"{name.lower()}@{DEMO_EMAIL_DOMAIN}"


def remove_demo_data(db: Session) -> None:
    """Delete the demo group, everything in it, and the demo people. Does not commit."""
    group = db.query(Group).filter(Group.invite_code == DEMO_INVITE_CODE).first()
    if group is not None:
        # Completions point at tasks and turns without ON DELETE CASCADE
        db.query(Completion).filter(Completion.group_id == group.id).delete()
        # The database cascades turns, rotations, owed turns and nudges
        db.query(Task).filter(Task.group_id == group.id).delete()
        db.execute(delete(group_members).where(group_members.c.group_id == group.id))
        db.query(Group).filter(Group.id == group.id).delete()
    db.query(User).filter(User.email.like(f"%@{DEMO_EMAIL_DOMAIN}")).delete(
        synchronize_session=False
    )
    db.flush()
    db.expire_all()


def _add_task(
    db: Session,
    group: Group,
    rotation: list[User],
    name: str,
    emoji: str,
    category: str,
    due_at: datetime | None,
    interval_days: int | None = None,
    people_required: int = 1,
) -> Task:
    """Create a task, its rotation and its first turn, as the API does."""
    task = Task(
        name=name,
        emoji=emoji,
        category=category,
        group_id=group.id,
        schedule_type=SCHEDULE_RECURRING if interval_days else SCHEDULE_ONE_OFF,
        interval_days=interval_days,
        people_required=people_required,
    )
    db.add(task)
    db.flush()
    rotation_ids = [user.id for user in rotation]
    write_assignments(db, task.id, rotation_ids)
    open_turn(db, task, rotation_ids, rotation_start=0, due_at=due_at)
    db.flush()
    db.refresh(task)
    return task


def _complete(db: Session, task: Task, logged_by: User, done_by: list[User]) -> None:
    complete_turn(
        db,
        task,
        task.open_instance,
        logged_by_id=logged_by.id,
        done_by_ids=[user.id for user in done_by],
    )
    db.flush()
    db.expire(task)


def seed_demo(db: Session, reset: bool = False) -> Group:
    """
    Create the demo group and commit. Returns the group.

    Raises DemoExistsError if it is already there and reset is False.
    """
    if reset:
        remove_demo_data(db)
    elif db.query(Group).filter(Group.invite_code == DEMO_INVITE_CODE).first():
        raise DemoExistsError(
            f"The demo group is already there (invite code {DEMO_INVITE_CODE}). "
            "Run with --reset to recreate it."
        )

    now = clock.utcnow()
    days = lambda n: timedelta(days=n)  # noqa: E731

    people = [User(email=demo_email(name), name=name) for name, _ in DEMO_PEOPLE]
    db.add_all(people)
    db.flush()
    alex, sam, jordan, riley = people

    group = Group(
        name=DEMO_GROUP_NAME, invite_code=DEMO_INVITE_CODE, created_by=alex.id
    )
    db.add(group)
    db.flush()
    db.execute(
        insert(group_members),
        [
            {
                "user_id": user.id,
                "group_id": group.id,
                "joined_at": now - days(30) + timedelta(minutes=i),
                "role": role,
            }
            for i, (user, (_, role)) in enumerate(zip(people, DEMO_PEOPLE, strict=True))
        ],
    )

    everyone = [alex, sam, jordan, riley]

    # Weekly bins: Alex did their turn, then Jordan covered Sam's
    # (so Sam owes Jordan a turn, paid back on Jordan's next turn).
    # Riley is up next.
    bins = _add_task(
        db,
        group,
        [alex, sam, riley, jordan],
        "Take out the bins",
        "🗑️",
        "cleaning",
        now - days(9),
        7,
    )
    _complete(db, bins, alex, [alex])
    _complete(db, bins, jordan, [jordan])

    # Daily dishes, overdue since yesterday, and Alex has nudged Sam about it
    dishes = _add_task(
        db, group, [sam, alex, jordan, riley], "Wash the dishes", "🍽️", "cooking",
        now - days(1), 1,
    )  # fmt: skip
    db.add(
        Nudge(
            instance_id=dishes.open_instance.id,
            from_user_id=alex.id,
            to_user_id=sam.id,
            created_at=now - timedelta(hours=3),
        )
    )

    # Fortnightly deep clean, two people per turn
    _add_task(
        db, group, everyone, "Clean the bathroom", "🛁", "cleaning", now + days(3), 14,
        people_required=2,
    )  # fmt: skip

    # Hoovering, only some people are in the rotation
    _add_task(
        db, group, [riley, jordan], "Hoover the living room", "🧹", "cleaning",
        now + days(2), 7,
    )  # fmt: skip

    # Feeding the cat, done a few times already
    cat = _add_task(
        db, group, [jordan, riley, sam], "Feed the cat", "🐈", "pets", now - days(2), 1
    )
    _complete(db, cat, jordan, [jordan])
    _complete(db, cat, riley, [riley])

    # One-offs: one still to do, one already done (shows in the logbook)
    _add_task(
        db, group, [alex, sam], "Defrost the freezer", "🧊", "kitchen", now + days(5)
    )
    fridge = _add_task(
        db, group, [riley], "Clear out the fridge", "🧽", "kitchen", now - days(1)
    )
    _complete(db, fridge, riley, [riley])

    db.commit()
    return group


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--reset", action="store_true", help="delete the demo group and recreate it"
    )
    args = parser.parse_args(argv)

    if settings.ENVIRONMENT == "production":
        print("Refusing to add demo data: ENVIRONMENT is production.", file=sys.stderr)
        return 1

    from app.database import SessionLocal

    with SessionLocal() as db:
        try:
            group = seed_demo(db, reset=args.reset)
        except DemoExistsError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Created '{group.name}' (invite code {group.invite_code}) with:")
    for name, role in DEMO_PEOPLE:
        print(f"  {name:<8} {demo_email(name):<22} {role}")
    print("Sign in with an email code: in development it's printed in the API log.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
