"""Main FastAPI application for Cracken API."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import auth, completions, groups, nudges, tasks
from app.config import Settings, settings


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
    )
    if config.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.CORS_ORIGINS,
            # Auth is a Bearer token header, not cookies
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    return app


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
def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}
