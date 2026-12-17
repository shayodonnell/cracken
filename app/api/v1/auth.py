"""Sign-in endpoints. There are no passwords: people sign in with Apple, or
with a 6-digit code sent to their email. Either way creates the account the
first time, and both find the same account for the same (verified) email.

Signing in returns a short-lived access token and a long-lived refresh token.
/refresh swaps the refresh token for new ones (the old one stops working),
and /logout revokes it."""

import logging
import secrets
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, status
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import settings
from app.core import apple, clock, rate_limit
from app.core.security import (
    create_access_token,
    email_code_matches,
    generate_email_code,
    generate_refresh_token,
    hash_email_code,
    hash_refresh_token,
)
from app.database import get_db
from app.models.email_login_code import EmailLoginCode
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.user import (
    AccountDelete,
    AppleSignIn,
    EmailCodeRequest,
    EmailCodeVerify,
    RefreshRequest,
    Token,
    UserResponse,
    UserUpdate,
)
from app.services import email as email_service
from app.services.membership import take_out_of_group

logger = logging.getLogger(__name__)

router = APIRouter()


def _token_for(
    db: Session, user: User, is_new_user: bool, family_id: str | None = None
) -> dict:
    """Issue an access token and a refresh token, and commit.

    A new sign-in starts a new refresh token family; /refresh passes the
    family of the token it replaces.
    """
    now = clock.utcnow()
    refresh_token = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(refresh_token),
            family_id=family_id or secrets.token_hex(16),
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
    )
    # Tidy up this user's dead tokens while we're here
    db.query(RefreshToken).filter(
        RefreshToken.user_id == user.id, RefreshToken.expires_at <= now
    ).delete(synchronize_session=False)
    db.commit()

    # sub must be a string for JWT
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "is_new_user": is_new_user,
    }


def _revoke_family(db: Session, family_id: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=clock.utcnow())
    )


def _default_name(email: str) -> str:
    return email.split("@", 1)[0][:100]


TOO_MANY = {429: {"description": "Too many requests, try again later"}}


@router.post(
    "/email/start",
    status_code=status.HTTP_202_ACCEPTED,
    responses={503: {"description": "The email couldn't be sent"}, **TOO_MANY},
)
def start_email_sign_in(
    data: EmailCodeRequest, request: Request, db: Session = Depends(get_db)
):
    """
    Email a 6-digit sign-in code. Works for new and existing accounts alike,
    so the response never reveals whether the email has an account.

    Asking again replaces the previous code. Limited per email address and
    per client IP.
    """
    rate_limit.hit(db, rate_limit.EMAIL_START_PER_IP, rate_limit.client_ip(request))
    rate_limit.hit(db, rate_limit.EMAIL_START_PER_EMAIL, data.email)
    code = generate_email_code()
    login_code = (
        db.query(EmailLoginCode).filter(EmailLoginCode.email == data.email).first()
    )
    if login_code is None:
        login_code = EmailLoginCode(email=data.email)
        db.add(login_code)
    login_code.code_hash = hash_email_code(data.email, code)
    login_code.expires_at = clock.utcnow() + timedelta(
        minutes=settings.EMAIL_CODE_EXPIRE_MINUTES
    )
    login_code.attempts = 0
    db.commit()

    try:
        email_service.send_login_code(data.email, code)
    except email_service.EmailSendError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't send the email, try again shortly",
        ) from None
    return {"detail": "If the address is valid, a code is on its way"}


@router.post(
    "/email/verify",
    response_model=Token,
    responses={400: {"description": "Invalid or expired code"}, **TOO_MANY},
)
def verify_email_sign_in(
    data: EmailCodeVerify, request: Request, db: Session = Depends(get_db)
):
    """
    Sign in with the emailed code. Creates the account if the email is new
    (using `name`, or the part of the email before the @).

    A code works once, for EMAIL_CODE_EXPIRE_MINUTES, and stops working after
    EMAIL_CODE_MAX_ATTEMPTS wrong guesses. Limited per client IP.
    """
    rate_limit.hit(db, rate_limit.EMAIL_VERIFY_PER_IP, rate_limit.client_ip(request))
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired code"
    )
    # Lock it, so two guesses at once can't both get through
    login_code = (
        db.query(EmailLoginCode)
        .filter(EmailLoginCode.email == data.email)
        .with_for_update()
        .first()
    )
    if (
        login_code is None
        or login_code.expires_at <= clock.utcnow()
        or login_code.attempts >= settings.EMAIL_CODE_MAX_ATTEMPTS
    ):
        raise invalid

    if not email_code_matches(data.email, data.code, login_code.code_hash):
        login_code.attempts += 1
        db.commit()
        raise invalid

    # Used up
    db.delete(login_code)

    user = db.query(User).filter(User.email == data.email).first()
    is_new_user = user is None
    if is_new_user:
        user = User(email=data.email, name=data.name or _default_name(data.email))
        db.add(user)
    db.commit()
    db.refresh(user)
    return _token_for(db, user, is_new_user)


@router.post(
    "/apple",
    response_model=Token,
    responses={
        401: {"description": "Invalid Apple identity token"},
        400: {"description": "Apple did not share an email for a new account"},
        409: {"description": "Email belongs to an account linked to another Apple ID"},
        **TOO_MANY,
    },
)
def sign_in_with_apple(
    data: AppleSignIn, request: Request, db: Session = Depends(get_db)
):
    """
    Sign in with Apple. Finds the account by Apple ID, or else by the
    (verified) email Apple shares, linking the two; otherwise creates one.

    Apple only shares the person's name with the app on their first sign-in,
    so the app should pass it on then. Limited per client IP.
    """
    rate_limit.hit(db, rate_limit.APPLE_PER_IP, rate_limit.client_ip(request))
    try:
        identity = apple.verify_identity_token(data.identity_token, data.nonce)
    except apple.AppleTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Apple identity token",
        ) from None

    user = db.query(User).filter(User.apple_sub == identity.sub).first()
    if user is not None:
        return _token_for(db, user, is_new_user=False)

    if identity.email is None or not identity.email_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Apple did not share a verified email",
        )

    user = db.query(User).filter(User.email == identity.email).first()
    is_new_user = user is None
    if is_new_user:
        user = User(
            email=identity.email,
            name=data.name or _default_name(identity.email),
            apple_sub=identity.sub,
        )
        db.add(user)
    elif user.apple_sub is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email's account is linked to a different Apple ID",
        )
    else:
        user.apple_sub = identity.sub
    db.commit()
    db.refresh(user)
    return _token_for(db, user, is_new_user)


@router.post(
    "/refresh",
    response_model=Token,
    responses={401: {"description": "Invalid refresh token"}, **TOO_MANY},
)
def refresh_tokens(
    data: RefreshRequest, request: Request, db: Session = Depends(get_db)
):
    """
    Swap a refresh token for a new access token and a new refresh token.
    The old refresh token stops working, so the app must keep the new one.

    Reusing an old refresh token means a copy has leaked: that sign-in's
    tokens are all revoked and the person has to sign in again. So the app
    should never send two refreshes at once. Limited per client IP.
    """
    rate_limit.hit(db, rate_limit.REFRESH_PER_IP, rate_limit.client_ip(request))
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    # Lock it, so the same token can't be swapped twice at once
    token = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_refresh_token(data.refresh_token))
        .with_for_update()
        .first()
    )
    if token is None:
        raise invalid
    if token.revoked_at is not None:
        _revoke_family(db, token.family_id)
        db.commit()
        raise invalid
    if token.expires_at <= clock.utcnow():
        raise invalid

    token.revoked_at = clock.utcnow()
    user = db.get(User, token.user_id)
    return _token_for(db, user, is_new_user=False, family_id=token.family_id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(data: RefreshRequest, db: Session = Depends(get_db)):
    """
    Sign out on this device: revoke the refresh token (and any it was
    rotated from). Needs no access token, so it works after that has run
    out. Unknown or already-revoked tokens are fine too.

    Access tokens already issued keep working until they run out, so the
    app should throw its copy away.
    """
    token = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_refresh_token(data.refresh_token))
        .first()
    )
    if token is not None:
        _revoke_family(db, token.family_id)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=UserResponse,
    responses={401: {"description": "Could not validate credentials"}},
)
def get_current_user_info(current_user: User = Depends(get_current_user)):
    """Get the signed-in user's information."""
    return current_user


@router.patch(
    "/me",
    response_model=UserResponse,
    responses={401: {"description": "Could not validate credentials"}},
)
def update_current_user(
    data: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Change the signed-in user's name."""
    current_user.name = data.name
    db.commit()
    db.refresh(current_user)
    return current_user


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"description": "Could not validate credentials"}},
)
def delete_current_user(
    data: AccountDelete | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Delete the signed-in account and the personal data that goes with it.

    The person leaves each of their groups as if they had left it themselves:
    their rotation places and open turns pass to the next person, admin
    passes to the oldest remaining member, and a group they were the last
    member of is deleted. Their nudges, owed turns and any pending sign-in
    code are deleted. Shared history stays in the groups' logbooks without
    them: completions they logged show no logger, and they drop out of who
    did or was responsible for each turn.

    For Sign in with Apple accounts, send apple_authorization_code (a fresh
    code from the app) so Apple's sign-in can be revoked too. The account is
    deleted even if that fails.
    """
    apple_code = data.apple_authorization_code if data else None
    has_apple = current_user.apple_sub is not None

    for group in list(current_user.groups):
        take_out_of_group(db, group, current_user.id)
    # Their memberships are gone already; don't let the delete look for them
    db.expire(current_user, ["groups"])
    db.query(EmailLoginCode).filter(EmailLoginCode.email == current_user.email).delete()
    db.delete(current_user)
    db.commit()

    if has_apple and apple_code:
        try:
            apple.revoke_sign_in(apple_code)
        except apple.AppleRevokeError as e:
            logger.error("Could not revoke Sign in with Apple: %s", e)
    elif has_apple:
        logger.warning("Deleted an Apple account without revoking Apple sign-in")
    return None
