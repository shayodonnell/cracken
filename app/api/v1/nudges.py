"""Nudge endpoints: remind the people responsible for a turn."""

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_group_member, get_current_user
from app.core import clock, rate_limit
from app.database import get_db
from app.models.group import Group
from app.models.nudge import Nudge
from app.models.task import Task
from app.models.task_instance import INSTANCE_OPEN, TaskInstance
from app.models.user import User
from app.schemas.completion import UserSummary
from app.schemas.nudge import NudgeResponse
from app.services.nudges import cooldown_remaining

# Mounted under /groups/{group_id}/tasks
task_router = APIRouter()
# Mounted under /groups/{group_id}/nudges
router = APIRouter()


def to_response(nudge: Nudge) -> NudgeResponse:
    instance = nudge.instance
    return NudgeResponse(
        id=nudge.id,
        task_id=instance.task_id,
        task_name=instance.task.name,
        instance_id=instance.id,
        due_at=instance.due_at,
        from_user=UserSummary.model_validate(nudge.from_user),
        to_user=UserSummary.model_validate(nudge.to_user),
        created_at=nudge.created_at,
        seen=nudge.seen_at is not None,
    )


def nudge_query(db: Session):
    """Base query for nudges, loading everything to_response needs."""
    return db.query(Nudge).options(
        joinedload(Nudge.instance).joinedload(TaskInstance.task),
        joinedload(Nudge.from_user),
        joinedload(Nudge.to_user),
    )


@task_router.post(
    "/{task_id}/nudge",
    response_model=list[NudgeResponse],
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"},
        400: {"description": "You're the only one responsible for this turn"},
        409: {"description": "Task has no open turn"},
        429: {
            "description": "You nudged this turn too recently, "
            "or are sending too many nudges"
        },
    },
)
def nudge_task(
    group_id: int,
    task_id: int,
    _group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Nudge everyone responsible for a task's current turn (except yourself).

    A turn can be nudged at any time, overdue or not, but each person
    can nudge a given turn at most once every 24 hours.

    Each person can also send at most 30 nudge requests an hour (rate_limit.NUDGE_PER_USER).

    Returns:
        One nudge per person nudged
    """
    rate_limit.hit(db, rate_limit.NUDGE_PER_USER, current_user.id)
    task = (
        db.query(Task)
        .filter(
            Task.id == task_id,
            Task.group_id == group_id,
            Task.is_active.is_(True),
        )
        .first()
    )
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )

    # Lock the open turn, so two quick taps can't both get past the rate limit
    instance = (
        db.query(TaskInstance)
        .filter(
            TaskInstance.task_id == task_id,
            TaskInstance.status == INSTANCE_OPEN,
        )
        .with_for_update()
        .first()
    )
    if not instance:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Task has no open turn"
        )

    now = clock.utcnow()

    recipients = [user for user in instance.assignees if user.id != current_user.id]
    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You're the only one responsible for this turn",
        )

    last_nudged_at = (
        db.query(func.max(Nudge.created_at))
        .filter(
            Nudge.instance_id == instance.id,
            Nudge.from_user_id == current_user.id,
        )
        .scalar()
    )
    remaining = cooldown_remaining(last_nudged_at, now)
    if remaining is not None:
        hours = math.ceil(remaining.total_seconds() / 3600)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"You already nudged this turn. Try again in {hours} hour{'s' if hours != 1 else ''}",
            headers={"Retry-After": str(math.ceil(remaining.total_seconds()))},
        )

    nudges = [
        Nudge(
            instance_id=instance.id,
            from_user_id=current_user.id,
            to_user_id=user.id,
            created_at=now,
        )
        for user in sorted(recipients, key=lambda u: u.id)
    ]
    db.add_all(nudges)
    db.commit()

    ids = [nudge.id for nudge in nudges]
    created = nudge_query(db).filter(Nudge.id.in_(ids)).order_by(Nudge.id).all()
    return [to_response(nudge) for nudge in created]


@router.get(
    "/me",
    response_model=list[NudgeResponse],
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found"},
    },
)
def my_nudges(
    group_id: int,
    unseen_only: bool = Query(False, description="Only nudges not yet marked as seen"),
    _group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Nudges you've received in this group, newest first.

    Only nudges about turns that are still open are shown: once a turn
    is done, its nudges no longer need attention.
    """
    query = (
        nudge_query(db)
        .join(Nudge.instance)
        .join(TaskInstance.task)
        .filter(
            Nudge.to_user_id == current_user.id,
            TaskInstance.status == INSTANCE_OPEN,
            Task.group_id == group_id,
            Task.is_active.is_(True),
        )
    )
    if unseen_only:
        query = query.filter(Nudge.seen_at.is_(None))
    nudges = query.order_by(Nudge.created_at.desc(), Nudge.id.desc()).all()
    return [to_response(nudge) for nudge in nudges]


@router.post(
    "/{nudge_id}/seen",
    response_model=NudgeResponse,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Nudge not found"},
    },
)
def mark_nudge_seen(
    group_id: int,
    nudge_id: int,
    _group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark a nudge you received as seen. Marking it again changes nothing."""
    nudge = (
        nudge_query(db)
        .join(Nudge.instance)
        .join(TaskInstance.task)
        .filter(
            Nudge.id == nudge_id,
            Nudge.to_user_id == current_user.id,
            Task.group_id == group_id,
        )
        .first()
    )
    if not nudge:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Nudge not found"
        )

    if nudge.seen_at is None:
        nudge.seen_at = clock.utcnow()
        db.commit()
        db.refresh(nudge)
    return to_response(nudge)
