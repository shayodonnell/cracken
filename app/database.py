from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings

# Create database engine. pre_ping replaces connections the database or
# its pooler closed while idle, so a request never gets a dead one; recycle
# retires connections after 10 minutes for the same reason.
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_recycle=600)

# Create SessionLocal class for database sessions
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Create Base class for declarative models
Base = declarative_base()


def get_db():
    """
    Dependency function that provides a database session.
    Use this with FastAPI's Depends() to inject a database session into routes.

    Example:
        @router.get("/items")
        def get_items(db: Session = Depends(get_db)):
            return db.query(Item).all()
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
