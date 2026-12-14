"""The /health endpoint checks that the database answers."""

from sqlalchemy.exc import OperationalError

from app.database import get_db
from app.main import app


def test_health_ok_when_database_answers(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "ok"}


class UnreachableSession:
    """Stands in for a session whose database can't be reached."""

    def execute(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))


def test_health_503_when_database_unreachable(client):
    app.dependency_overrides[get_db] = lambda: UnreachableSession()
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": "unreachable"}
