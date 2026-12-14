from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String

from app.database import Base


class EmailLoginCode(Base):
    """A one-time sign-in code sent to an email address.

    One live code per email: asking again replaces it. The code itself is
    never stored, only an HMAC of it (see app/core/security.py).
    """

    __tablename__ = "email_login_codes"

    id = Column(Integer, primary_key=True)
    # Stored lowercase
    email = Column(String(255), unique=True, nullable=False)
    code_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    # Wrong guesses so far; the code stops working after MAX_ATTEMPTS
    attempts = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
