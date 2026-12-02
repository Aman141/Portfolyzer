def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_startup_creates_schema(client):
    from sqlalchemy import inspect

    from portfolyzer.db import engine

    tables = set(inspect(engine).get_table_names())
    assert {"account", "instrument", "snapshot", "position", "cash_balance", "fx_rate"} <= tables
