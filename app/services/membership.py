"""Taking people out of groups: leaving, being removed, deleting an account."""

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models.group import Group, group_members
from app.services.rotation import remove_from_rotations


def get_member_count(group_id: int, db: Session) -> int:
    """Get the number of members in a group."""
    count = db.execute(
        select(func.count())
        .select_from(group_members)
        .where(group_members.c.group_id == group_id)
    ).scalar()
    return count or 0


def promote_oldest_member(group_id: int, exclude_user_id: int, db: Session) -> int:
    """
    Promote the oldest member to admin.

    Args:
        group_id: ID of the group
        exclude_user_id: User ID to exclude from promotion (the leaving admin)
        db: Database session

    Returns:
        User ID of the new admin, or None if no other members exist
    """
    # Find oldest member (excluding current admin)
    oldest = db.execute(
        select(group_members.c.user_id)
        .where(
            group_members.c.group_id == group_id,
            group_members.c.user_id != exclude_user_id,
        )
        .order_by(group_members.c.joined_at.asc())
        .limit(1)
    ).scalar()

    if not oldest:
        return None

    # Update role to admin
    db.execute(
        update(group_members)
        .where(group_members.c.group_id == group_id, group_members.c.user_id == oldest)
        .values(role="admin")
    )

    # Update group creator
    group = db.query(Group).filter(Group.id == group_id).first()
    if group:
        group.created_by = oldest

    return oldest


def take_out_of_group(db: Session, group: Group, user_id: int) -> None:
    """
    Take a member out of a group.

    The last member out deletes the group (with its tasks and logbook).
    Otherwise: an admin leaving hands admin to the oldest remaining member,
    and the member comes out of every rotation in the group.

    Does not commit.
    """
    if get_member_count(group.id, db) == 1:
        db.delete(group)
        db.flush()
        return

    role = db.execute(
        select(group_members.c.role).where(
            group_members.c.group_id == group.id,
            group_members.c.user_id == user_id,
        )
    ).scalar()
    if role == "admin":
        promote_oldest_member(group.id, user_id, db)

    remove_from_rotations(db, group.id, user_id)
    db.execute(
        delete(group_members).where(
            group_members.c.group_id == group.id,
            group_members.c.user_id == user_id,
        )
    )
    db.flush()
