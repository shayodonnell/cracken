from app.main import app
from app.openapi_schema import SCHEMA_PATH, render


def test_committed_schema_is_current():
    committed = SCHEMA_PATH.read_text(encoding="utf-8")
    assert committed == render(), (
        "openapi.json is out of date: run `python -m app.openapi_schema`"
    )


def test_operation_ids_are_function_names():
    ids = [
        operation["operationId"]
        for path in app.openapi()["paths"].values()
        for operation in path.values()
    ]
    assert len(ids) == len(set(ids))
    assert "get_task" in ids
    assert "start_email_sign_in" in ids
