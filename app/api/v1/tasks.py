"""Task management endpoints."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_current_group_member
from app.database import get_db
from app.models.task import Task, task_assignments
from app.models.task_instance import TaskInstance, INSTANCE_OPEN
from app.models.group import Group, group_members
from app.models.user import User
from app.schemas.task import (
    TaskCreate, TaskUpdate, TaskResponse, TaskAssignmentUpdate, check_schedule,
)
from app.services.rotation import open_turn

router = APIRouter()


def check_enough_assignees(people_required: int, assignee_count: int) -> None:
    """
    Make sure a task has at least as many assigned users as it needs per turn.

    Raises:
        HTTPException: 400 if too few users are assigned
    """
    if assignee_count < people_required:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Task needs {people_required} people per turn "
                f"but only {assignee_count} assigned"
            ),
        )


def write_assignments(db: Session, task_id: int, user_ids: List[int]) -> None:
    """
    Insert assignments for a task, using list order as rotation order.

    Callers must delete any existing assignments for the task first.
    """
    for position, user_id in enumerate(user_ids):
        db.execute(
            task_assignments.insert().values(
                task_id=task_id,
                user_id=user_id,
                position=position,
            )
        )


def verify_admin_role(group_id: int, user_id: int, db: Session) -> None:
    """
    Verify user is an admin of a group.

    Args:
        group_id: Group ID
        user_id: User ID
        db: Database session

    Raises:
        HTTPException: 403 if not an admin
    """
    role = db.execute(
        select(group_members.c.role).where(
            group_members.c.group_id == group_id,
            group_members.c.user_id == user_id
        )
    ).scalar()

    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only group admins can perform this action"
        )


@router.post(
    "",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found"},
        400: {"description": "Assigned user IDs are not members of this group / Too few assigned users"}
    }
)
def create_task(
    group_id: int,
    task_data: TaskCreate,
    group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create a new task in a group.

    Any member of the group can create tasks. By default, tasks are assigned
    to all current group members. Optionally specify assigned_user_ids to
    assign to specific members only; their order is the rotation order.
    At least people_required users must be assigned.

    The task's first turn is created straight away, with the first
    people_required users in the rotation responsible. due_at is when
    that turn is due (required for recurring tasks).

    Args:
        group_id: ID of the group
        task_data: Task creation data (name, emoji, category, assigned_user_ids)
        current_user: Authenticated user
        db: Database session

    Returns:
        Created task with assigned users

    Raises:
        HTTPException: 404 if group not found, 403 if not a member,
                      400 if assigned_user_ids contains non-members
    """
    # Determine who to assign the task to
    if task_data.assigned_user_ids is None:
        # Default: assign to all current group members
        assigned_user_ids = [member.id for member in group.members]
    else:
        # Use provided list (can be empty)
        assigned_user_ids = task_data.assigned_user_ids

    # Validate: all assigned users must be group members
    if assigned_user_ids:
        group_member_ids = {member.id for member in group.members}
        invalid_ids = set(assigned_user_ids) - group_member_ids

        if invalid_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Users {list(invalid_ids)} are not members of this group"
            )

    check_enough_assignees(task_data.people_required, len(assigned_user_ids))

    # Create task
    new_task = Task(
        name=task_data.name,
        emoji=task_data.emoji,
        category=task_data.category,
        group_id=group_id,
        schedule_type=task_data.schedule_type,
        interval_days=task_data.interval_days,
        people_required=task_data.people_required,
    )

    db.add(new_task)
    db.flush()  # Get task.id before adding assignments

    write_assignments(db, new_task.id, assigned_user_ids)

    open_turn(db, new_task, assigned_user_ids, rotation_start=0, due_at=task_data.due_at)

    db.commit()
    db.refresh(new_task)

    return new_task


@router.get(
    "",
    response_model=List[TaskResponse],
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found"}
    }
)
def list_tasks(
    group_id: int,
    include_inactive: bool = Query(False, description="Include soft-deleted tasks"),
    open_only: bool = Query(False, description="Only tasks with an open turn (the to-do list)"),
    responsible_user_id: Optional[int] = Query(
        None, description="Only tasks whose open turn this user is responsible for"
    ),
    group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db)
):
    """
    List all tasks in a group.

    By default, only active tasks are returned. Use include_inactive=true
    to also see soft-deleted tasks. Use open_only=true for the to-do list
    (finished one-off tasks drop out), and responsible_user_id to see
    whose turn it is.

    Args:
        group_id: ID of the group
        include_inactive: Whether to include inactive (deleted) tasks
        current_user: Authenticated user
        db: Database session

    Returns:
        List of tasks in the group

    Raises:
        HTTPException: 404 if group not found, 403 if not a member
    """
    # Build query
    query = db.query(Task).filter(Task.group_id == group_id)

    # Filter by active status
    if not include_inactive:
        query = query.filter(Task.is_active == True)

    if open_only:
        query = query.filter(Task.instances.any(TaskInstance.status == INSTANCE_OPEN))

    if responsible_user_id is not None:
        query = query.filter(Task.instances.any(
            (TaskInstance.status == INSTANCE_OPEN)
            & TaskInstance.assignees.any(User.id == responsible_user_id)
        ))

    # Order by created date (newest first)
    tasks = query.order_by(Task.created_at.desc()).all()

    return tasks


@router.get(
    "/{task_id}",
    response_model=TaskResponse,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"}
    }
)
def get_task(
    group_id: int,
    task_id: int,
    group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db)
):
    """
    Get details of a specific task.

    Args:
        group_id: ID of the group
        task_id: ID of the task
        current_user: Authenticated user
        db: Database session

    Returns:
        Task details

    Raises:
        HTTPException: 404 if group/task not found, 403 if not a member
    """
    # Get task
    task = db.query(Task).filter(
        Task.id == task_id,
        Task.group_id == group_id
    ).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found"
        )

    return task


@router.patch(
    "/{task_id}",
    response_model=TaskResponse,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"},
        400: {"description": "Too few assigned users for people_required"},
        422: {"description": "Schedule fields are inconsistent"}
    }
)
def update_task(
    group_id: int,
    task_id: int,
    task_data: TaskUpdate,
    group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db)
):
    """
    Update a task's details.

    Any member can update any task in the group. Only provided fields
    will be updated (partial update).

    Args:
        group_id: ID of the group
        task_id: ID of the task
        task_data: Fields to update (name, emoji, category, schedule fields)
        current_user: Authenticated user
        db: Database session

    Returns:
        Updated task

    Raises:
        HTTPException: 404 if group/task not found, 403 if not a member
    """
    # Get task
    task = db.query(Task).filter(
        Task.id == task_id,
        Task.group_id == group_id
    ).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found"
        )

    # Only fields the client actually sent (exclude_unset=True)
    update_data = task_data.model_dump(exclude_unset=True)

    # Switching to one-off clears the interval unless one was sent
    if update_data.get("schedule_type") == "one_off":
        update_data.setdefault("interval_days", None)

    # Check the schedule as it will be after the update
    schedule_type = update_data.get("schedule_type", task.schedule_type)
    interval_days = update_data.get("interval_days", task.interval_days)
    try:
        check_schedule(schedule_type, interval_days)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e)
        )

    if "people_required" in update_data:
        check_enough_assignees(update_data["people_required"], len(task.assigned_users))

    for field, value in update_data.items():
        setattr(task, field, value)

    db.commit()
    db.refresh(task)

    return task


@router.put(
    "/{task_id}/assignments",
    response_model=TaskResponse,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group"},
        404: {"description": "Group not found / Task not found"},
        400: {"description": "Assigned user IDs are not members of this group / Too few assigned users"}
    }
)
def update_task_assignments(
    group_id: int,
    task_id: int,
    assignment_data: TaskAssignmentUpdate,
    group: Group = Depends(get_current_group_member),
    db: Session = Depends(get_db)
):
    """
    Update which users are assigned to a task.

    Any member can update task assignments. This completely replaces
    existing assignments with the new list, whose order becomes the
    rotation order. At least people_required users must be assigned.

    Args:
        group_id: ID of the group
        task_id: ID of the task
        assignment_data: New list of user IDs to assign
        current_user: Authenticated user
        db: Database session

    Returns:
        Updated task with new assignments

    Raises:
        HTTPException: 404 if group/task not found, 403 if not a member,
                      400 if assigned_user_ids contains non-members
    """
    # Get task
    task = db.query(Task).filter(
        Task.id == task_id,
        Task.group_id == group_id
    ).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found"
        )

    # Validate: all assigned users must be group members
    assigned_user_ids = assignment_data.assigned_user_ids
    if assigned_user_ids:
        group_member_ids = {member.id for member in group.members}
        invalid_ids = set(assigned_user_ids) - group_member_ids

        if invalid_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Users {list(invalid_ids)} are not members of this group"
            )

    check_enough_assignees(task.people_required, len(assigned_user_ids))

    # Delete all existing assignments
    db.execute(
        delete(task_assignments).where(task_assignments.c.task_id == task_id)
    )

    write_assignments(db, task_id, assigned_user_ids)

    db.commit()
    db.refresh(task)

    return task


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"description": "Could not validate credentials"},
        403: {"description": "Not a member of this group / Only group admins can perform this action"},
        404: {"description": "Group not found / Task not found"}
    }
)
def delete_task(
    group_id: int,
    task_id: int,
    group: Group = Depends(get_current_group_member),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Soft delete a task.

    Only admins can delete tasks. This is a soft delete - the task
    is marked as inactive (is_active=False) but not physically removed.
    Completion history is preserved.

    Args:
        group_id: ID of the group
        task_id: ID of the task
        current_user: Authenticated user (must be admin)
        db: Database session

    Returns:
        None (204 No Content)

    Raises:
        HTTPException: 404 if group/task not found, 403 if not admin
    """
    # Verify admin role
    verify_admin_role(group_id, current_user.id, db)

    # Get task
    task = db.query(Task).filter(
        Task.id == task_id,
        Task.group_id == group_id
    ).first()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found"
        )

    # Soft delete. The open turn goes too, as nobody needs to do it now.
    task.is_active = False
    if task.open_instance is not None:
        db.delete(task.open_instance)
    db.commit()

    return None
