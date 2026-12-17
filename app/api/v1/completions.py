"""Task completion logic endpoints."""

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_current_group_member, get_current_user
from app.database import get_db
from app.models.completion import Completion
from app.models.group import Group
from app.models.task import Task
from app.models.task_instance import INSTANCE_OPEN, TaskInstance
from app.models.user import User
from app.schemas.completion import (
    CompletionCreate,
    CompletionLogEntry,
    CompletionResponse,
    UserSummary,
)
from app.services.rotation import complete_turn

router = APIRouter()


def to_response(completion: Completion) -> CompletionResponse:
    """Build the response for a newly logged completion."""
    return CompletionResponse(
        id=completion.id,
        task_id=completion.task_id,
        instance_id=completion.instance_id,
        group_id=completion.group_id,
        logged_by_id=completion.logged_by_id,
        done_by_ids=sorted(user.id for user in completion.done_by),
        completed_at=completion.completed_at,
    )


def to_log_entry(completion: Completion) -> CompletionLogEntry:
    """Build a logbook entry from a completion (with its relationships loaded)."""
    instance = completion.instance
    return CompletionLogEntry(
        id=completion.id,
        task_id=completion.task_id,
        task_name=completion.task.name,
        instance_id=completion.instance_id,
        due_at=instance.due_at if instance else None,
        completed_at=completion.completed_at,
        logged_by=UserSummary.model_validate(completion.logged_by)
        if completion.logged_by
        else None,
        done_by=[
            UserSummary.model_validate(u)
            for u in sorted(completion.done_by, key=lambda u: u.id)
        ],
        responsible=[
            UserSummary.model_validate(u)
            for u in sorted(instance.assignees, key=lambda u: u.id)
        ]
        if instance
        else [],
    )


def logbook_query(db: Session, group_id: int):
    """Base query for logbook entries, loading everything to_log_entry needs."""
    return (
        db.query(Completion)
        .options(
            joinedload(Completion.logged_by),
            joinedload(Completion.task),
            selectinload(Completion.instance).selectinload(TaskInstance.assignees),
        )
        .filter(Completion.group_id == group_id)
    )


@router.post(
    "/{task_id}",
    response_model=CompletionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"},
        400: {
            "description": "Cannot complete an inactive task / done_by_ids contains non-members"
        },
        409: {
            "description": "Task has no open turn (e.g. a one-off task that is already done)"
        },
    },
)
def mark_task_complete(
    group_id: int,
    task_id: int,
    data: CompletionCreate | None = Body(None),
    group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Log the current turn of a task as done.

    Any member of the group can log it, not just the people responsible:
    - By default, the person logging it is recorded as having done it
      (e.g. they did it themselves, or covered for someone).
    - Set done_by_ids to log it on someone else's behalf.

    For recurring tasks, the next turn is created straight away, with the
    next people in the rotation. next_due_from chooses whether its due
    date follows the original schedule (default) or counts from now.

    Args:
        group_id: ID of the group
        task_id: ID of the task to mark complete
        data: Optional done_by_ids and next_due_from
        group: Group object (verified via dependency)
        current_user: Authenticated user
        db: Database session

    Returns:
        Created completion record

    Raises:
        HTTPException: 404 if task not found, 400 if task is inactive or
                      done_by_ids has non-members, 409 if no open turn,
                      403 if not a group member
    """
    data = data or CompletionCreate()

    # Get task and validate it belongs to the group
    task = db.query(Task).filter(Task.id == task_id, Task.group_id == group_id).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )

    # Verify task is active
    if not task.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot complete an inactive task",
        )

    # Who did it: everyone listed must be in the group
    done_by_ids = data.done_by_ids or [current_user.id]
    invalid_ids = set(done_by_ids) - {member.id for member in group.members}
    if invalid_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Users {sorted(invalid_ids)} are not members of this group",
        )

    # Lock the open turn, so two people logging at once can't both complete it
    instance = (
        db.query(TaskInstance)
        .filter(TaskInstance.task_id == task_id, TaskInstance.status == INSTANCE_OPEN)
        .with_for_update()
        .first()
    )

    if not instance:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task has no open turn to complete",
        )

    completion = complete_turn(
        db,
        task,
        instance,
        logged_by_id=current_user.id,
        done_by_ids=done_by_ids,
        next_due_from=data.next_due_from,
    )

    db.commit()
    db.refresh(completion)

    return to_response(completion)


@router.get(
    "",
    response_model=list[CompletionLogEntry],
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found"},
    },
)
def list_group_completions(
    group_id: int,
    task_id: int | None = Query(None, description="Filter by specific task"),
    user_id: int | None = Query(None, description="Filter by who did it"),
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(50, ge=1, le=100, description="Max number of records to return"),
    _group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db),
):
    """
    The group's logbook: completions, most recent first.

    Supports filtering by task or by who did it, and pagination via
    skip/limit parameters.

    Args:
        group_id: ID of the group
        task_id: Optional filter by specific task
        user_id: Optional filter by a user who did it
        skip: Number of records to skip (for pagination)
        limit: Max records to return (max 100)
        group: Group object (verified via dependency)
        db: Database session

    Returns:
        List of logbook entries

    Raises:
        HTTPException: 403 if not a group member
    """
    query = logbook_query(db, group_id)

    # Apply optional filters
    if task_id is not None:
        query = query.filter(Completion.task_id == task_id)

    if user_id is not None:
        query = query.filter(Completion.done_by.any(User.id == user_id))

    # Order by most recent first and apply pagination
    completions = (
        query.order_by(Completion.completed_at.desc(), Completion.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    return [to_log_entry(c) for c in completions]


@router.get(
    "/tasks/{task_id}",
    response_model=list[CompletionLogEntry],
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"},
    },
)
def get_task_completion_history(
    group_id: int,
    task_id: int,
    limit: int = Query(
        10, ge=1, le=50, description="Number of recent completions to return"
    ),
    _group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db),
):
    """
    Get completion history for a specific task, most recent first.

    Args:
        group_id: ID of the group
        task_id: ID of the task
        limit: Number of recent completions to return (max 50)
        group: Group object (verified via dependency)
        db: Database session

    Returns:
        List of logbook entries for the task

    Raises:
        HTTPException: 404 if task not found, 403 if not a group member
    """
    # Verify task exists and belongs to group
    task = db.query(Task).filter(Task.id == task_id, Task.group_id == group_id).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )

    completions = (
        logbook_query(db, group_id)
        .filter(Completion.task_id == task_id)
        .order_by(Completion.completed_at.desc(), Completion.id.desc())
        .limit(limit)
        .all()
    )

    return [to_log_entry(c) for c in completions]
