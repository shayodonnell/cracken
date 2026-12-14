"""Main FastAPI application for Cracken API."""

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1 import auth, completions, groups, nudges, tasks
from app.config import settings
from app.database import get_db

# Create FastAPI application instance
app = FastAPI(
    title=settings.PROJECT_NAME,
    debug=settings.DEBUG,
)

# Include API routers
app.include_router(
    auth.router, prefix=f"{settings.API_V1_PREFIX}/auth", tags=["Authentication"]
)

app.include_router(
    groups.router, prefix=f"{settings.API_V1_PREFIX}/groups", tags=["Groups"]
)

app.include_router(
    tasks.router,
    prefix=f"{settings.API_V1_PREFIX}/groups/{{group_id}}/tasks",
    tags=["Tasks"],
)

app.include_router(
    completions.router,
    prefix=f"{settings.API_V1_PREFIX}/groups/{{group_id}}/completions",
    tags=["Completions"],
)

app.include_router(
    nudges.task_router,
    prefix=f"{settings.API_V1_PREFIX}/groups/{{group_id}}/tasks",
    tags=["Nudges"],
)

app.include_router(
    nudges.router,
    prefix=f"{settings.API_V1_PREFIX}/groups/{{group_id}}/nudges",
    tags=["Nudges"],
)


@app.get("/")
def root():
    """Root endpoint - API welcome message."""
    return {"message": "Welcome to Cracken API", "docs": "/docs", "version": "1.0.0"}


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    """
    Health check endpoint.

    Runs a trivial query, so a load balancer or uptime monitor sees a 503
    when the API is up but can't reach its database.
    """
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "unreachable"},
        )
    return {"status": "healthy", "database": "ok"}
