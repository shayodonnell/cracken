"""Sign-in endpoints. There are no passwords: people sign in with Apple, or
with a 6-digit code sent to their email. Either way creates the account the
first time, and both find the same account for the same (verified) email."""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import settings
from app.core import apple, clock, rate_limit
from app.core.security import (
    create_access_token,
    email_code_matches,
    generate_email_code,
    hash_email_code,
)
from app.database import get_db
from app.models.email_login_code import EmailLoginCode
from app.models.user import User
from app.schemas.user import (
    AppleSignIn,
    EmailCodeRequest,
    EmailCodeVerify,
    Token,
    UserResponse,
    UserUpdate,
)
from app.services import email as email_service

router = APIRouter()


def _token_for(user: User, is_new_user: bool) -> dict:
    # sub must be a string for JWT
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "is_new_user": is_new_user,
    }


def _default_name(email: str) -> str:
    return email.split("@", 1)[0][:100]


TOO_MANY = {429: {"description": "Too many requests, try again later"}}


@router.post("/email/start", status_code=status.HTTP_202_ACCEPTED, responses=TOO_MANY)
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

    email_service.send_login_code(data.email, code)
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
    return _token_for(user, is_new_user)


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
        return _token_for(user, is_new_user=False)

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
    return _token_for(user, is_new_user)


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
