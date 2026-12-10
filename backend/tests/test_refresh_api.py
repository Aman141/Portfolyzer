from datetime import date, datetime, timezone

import pytest
from sqlmodel import Session, select

import refresh_api
from main import app
from portfolyzer import store
from portfolyzer.db import engine
from portfolyzer.models import Position, Snapshot
from portfolyzer.sources.trading212 import Trading212Client
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook, default_rows

LOCAL = {"x-portfolyzer": "1", "origin": "http://localhost:5173"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def fake_t212():
    responses = t212_raw()
    return Trading212Client("k", "s", transport=lambda req, t: (
        200, {}, responses["positions" if req.full_url.endswith("/positions") else "account_summary"]
    ))


@pytest.fixture
def env(tmp_path, client):
    with Session(engine) as session:
        store.reset(session)
    inbox, raw_root = tmp_path / "inbox", tmp_path / "raw"
    inbox.mkdir()
    deps = refresh_api.RefreshDeps(
        raw_root=raw_root, inbox=inbox, t212_client=fake_t212, fetch_ecb=lambda d, n: ecb_csv(),
        today=lambda: date(2026, 11, 30), now=lambda: datetime(2026, 11, 30, 15, tzinfo=timezone.utc),
    )
    app.dependency_overrides[refresh_api.refresh_deps] = lambda: deps
    yield deps, tmp_path
    app.dependency_overrides.pop(refresh_api.refresh_deps, None)


def upload(path, name="holdings-ZZ9999.xlsx"):
    return {"zerodha": (name, path.read_bytes(), XLSX)}


def test_refresh_with_uploaded_file(client, env):
    deps, tmp = env
    workbook = build_workbook(tmp / "holdings-ZZ9999.xlsx")
    response = client.post("/api/refresh", headers=LOCAL, files=upload(workbook))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["as_of"] == "2026-11-30"
    assert [s["step"] for s in body["steps"]] == ["zerodha", "trading212", "fx", "saved"]
    assert all(s["status"] == "ok" for s in body["steps"])
    assert "uploaded holdings-ZZ9999.xlsx: 3 holdings" in body["steps"][0]["detail"]
    # Same archive as the CLI: the uploaded bytes, unchanged.
    assert (deps.raw_root / "2026-11-30" / "zerodha" / "holdings.xlsx").read_bytes() == workbook.read_bytes()
    with Session(engine) as session:
        assert session.exec(select(Snapshot)).one().as_of == date(2026, 11, 30)
        assert len(session.exec(select(Position)).all()) == 7


def test_refresh_uses_newest_inbox_file_like_the_cli(client, env):
    deps, _ = env
    build_workbook(deps.inbox / "holdings-ZZ9999.xlsx")
    info = client.get("/api/refresh/info").json()
    assert info["inbox_file"] == "holdings-ZZ9999.xlsx" and info["running"] is False
    response = client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "false"})
    assert response.status_code == 200, response.text
    assert "holdings-ZZ9999.xlsx from data/inbox" in response.json()["steps"][0]["detail"]


def test_skip_zerodha(client, env):
    response = client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "true"})
    assert response.status_code == 200
    assert response.json()["steps"][0]["status"] == "skipped"
    assert "no earlier Zerodha data" in response.json()["steps"][0]["detail"]
    assert response.json()["version"] == "1"
    with Session(engine) as session:
        assert {p.price_source for p in session.exec(select(Position))} == {"trading212_api"}


def test_no_zerodha_file_and_not_skipped(client, env):
    response = client.post("/api/refresh", headers=LOCAL)
    assert response.status_code == 422
    assert response.json()["detail"]["step"] == "zerodha"


def test_invalid_zerodha_file_reports_rows_and_writes_nothing(client, env):
    deps, tmp = env
    rows = default_rows()
    rows[1]["Quantity Pledged (Margin)"] = 3
    bad = build_workbook(tmp / "holdings-ZZ9999.xlsx", rows)
    response = client.post("/api/refresh", headers=LOCAL, files=upload(bad))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["step"] == "zerodha" and "nothing was saved" in detail["message"]
    assert any("row 25 (BETAFIN): Quantity Pledged (Margin) is 3" in p for p in detail["problems"])
    assert not deps.raw_root.exists()
    with Session(engine) as session:
        assert session.exec(select(Snapshot)).all() == []


def test_trading212_failure_writes_nothing(client, env):
    deps, tmp = env
    deps.t212_client = lambda: Trading212Client("k", "s", transport=lambda r, t: (401, {}, b"Bad API key"))
    response = client.post("/api/refresh", headers=LOCAL, files=upload(build_workbook(tmp / "h.xlsx")))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["step"] == "trading212" and "rejected the credentials" in detail["message"]
    assert not deps.raw_root.exists()


def test_wrong_file_type_and_size(client, env, monkeypatch):
    _, tmp = env
    csv = tmp / "holdings.csv"
    csv.write_text("Instrument,Qty.\n")
    assert client.post("/api/refresh", headers=LOCAL, files={"zerodha": ("holdings.csv", csv.read_bytes(), "text/csv")}).status_code == 415
    monkeypatch.setattr(refresh_api, "MAX_UPLOAD_BYTES", 100)
    big = build_workbook(tmp / "holdings-ZZ9999.xlsx")
    assert client.post("/api/refresh", headers=LOCAL, files=upload(big)).status_code == 413


def test_one_refresh_at_a_time(client, env):
    assert refresh_api._lock.acquire(blocking=False)
    try:
        assert client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "true"}).status_code == 409
        assert client.get("/api/refresh/info").json()["running"] is True
    finally:
        refresh_api._lock.release()


def test_refresh_needs_the_write_guard(client, env):
    assert client.post("/api/refresh", data={"skip_zerodha": "true"}).status_code == 403  # no header
    evil = {"x-portfolyzer": "1", "origin": "https://evil.example"}
    assert client.post("/api/refresh", headers=evil, data={"skip_zerodha": "true"}).status_code == 403
