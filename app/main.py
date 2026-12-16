"""Main FastAPI application for Cracken API."""

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1 import auth, completions, groups, nudges, tasks
from app.config import Settings, settings
from app.core.observability import (
    RequestContextMiddleware,
    configure_logging,
    init_error_tracking,
)
from app.database import get_db


def operation_id(route: APIRoute) -> str:
    """Name each operation in the OpenAPI schema after its function.

    The default joins the function name, path and method
    (``get_task_api_v1_groups__group_id__tasks__task_id__get``); clients
    generated from the schema, such as the iOS app's, use these names.
    """
    return route.name


def build_app(config: Settings) -> FastAPI:
    """Create the FastAPI app with debug, API docs and CORS set from settings."""
    docs = config.docs_enabled
    app = FastAPI(
        title=config.PROJECT_NAME,
        debug=config.DEBUG,
        # None turns each page off; the schema route is what the docs read
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        generate_unique_id_function=operation_id,
    )
    if config.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.CORS_ORIGINS,
            # Auth is a Bearer token header, not cookies
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
            # Lets a browser client read the ID to quote in bug reports
            expose_headers=["X-Request-ID"],
        )
    # Added last, so it wraps everything else and sees every request
    app.add_middleware(RequestContextMiddleware)
    return app


configure_logging(settings)
init_error_tracking(settings)

# Create FastAPI application instance
app = build_app(settings)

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
    return {
        "message": "Welcome to Cracken API",
        "docs": "/docs" if settings.docs_enabled else None,
        "version": "1.0.0",
    }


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
