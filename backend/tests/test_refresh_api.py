import json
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
    assert [s["step"] for s in body["steps"]] == ["zerodha", "trading212", "fx", "cashflows", "saved"]
    assert all(s["status"] == "ok" for s in body["steps"] if s["step"] != "cashflows")  # no ledger: a warning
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


from tests.zerodha_ledger_fixture import ledger_csv, receipt  # noqa: E402

LEDGER = ledger_csv([receipt(date(2026, 3, 2), "10000.00", "10000.00")])


def ledger_upload(body=LEDGER, name="ledger-ZZ9999.csv"):
    return {"ledger": (name, body, "text/csv")}


def test_info_lists_ledger_files(client, env):
    deps, _ = env
    (deps.inbox / "ledger-ZZ9999.csv").write_bytes(LEDGER)
    (deps.inbox / "notes.csv").write_bytes(b"x")
    info = client.get("/api/refresh/info").json()
    assert [f["name"] for f in info["ledger_files"]] == ["ledger-ZZ9999.csv"]
    assert info["ledger_files"][0]["modified"].startswith("20")
    assert info["ledger_archived_from"] is None


def _archive(raw_root, day, **manifest):
    (raw_root / day / "zerodha" / "ledger").mkdir(parents=True)
    (raw_root / day / "manifest.json").write_text(json.dumps({"as_of": day, "sources": ["zerodha"], **manifest}))


def test_info_names_the_newest_usable_ledger_archive(client, env):
    deps, _ = env
    entry = [{"file": "01.csv", "name": "ledger-ZZ9999.csv"}]
    _archive(deps.raw_root, "2026-11-20", ledger=entry)  # from before ledger_usable existed: usable
    _archive(deps.raw_root, "2026-11-25")  # a ledger folder but no ledger in the manifest
    _archive(deps.raw_root, "2026-11-28", ledger=entry, ledger_usable=False)  # not carried forward
    assert client.get("/api/refresh/info").json()["ledger_archived_from"] == "2026-11-20"
    _archive(deps.raw_root, "2026-11-29", ledger=entry, ledger_usable=True)
    assert client.get("/api/refresh/info").json()["ledger_archived_from"] == "2026-11-29"


def test_upload_ledger_csv(client, env):
    deps, tmp = env
    workbook = build_workbook(tmp / "holdings-ZZ9999.xlsx")
    response = client.post("/api/refresh", headers=LOCAL, files={**upload(workbook), **ledger_upload()})
    assert response.status_code == 200, response.text
    archived = deps.raw_root / "2026-11-30" / "zerodha" / "ledger" / "01.csv"
    assert archived.read_bytes() == LEDGER
    manifest = json.loads((deps.raw_root / "2026-11-30" / "manifest.json").read_text())
    assert [e["origin"] for e in manifest["ledger"]] == ["upload"]


def test_upload_ledger_wrong_type_415(client, env):
    response = client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "false"},
                           files=ledger_upload(name="ledger.xlsx"))
    assert response.status_code == 415
    assert response.json()["detail"]["step"] == "ledger"


def test_upload_ledger_too_large_413(client, env, monkeypatch):
    monkeypatch.setattr(refresh_api, "MAX_LEDGER_BYTES", 100)
    response = client.post("/api/refresh", headers=LOCAL, files=ledger_upload(body=LEDGER + b"x" * 200))
    assert response.status_code == 413
    assert response.json()["detail"]["step"] == "ledger"


def test_skip_zerodha_ignores_ledger_upload(client, env):
    deps, _ = env
    response = client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "true"}, files=ledger_upload())
    assert response.status_code == 200, response.text
    assert not (deps.raw_root / "2026-11-30" / "zerodha").exists()


def test_cashflow_step_in_response(client, env):
    from tests.refresh_helpers import t212_client
    from tests.t212_transactions_fixture import item, page
    from tests.test_refresh_cashflows import fake_history

    deps, tmp = env
    deps.t212_client = lambda: t212_client(transactions=[page([item("DEPOSIT", 1000, "2026-01-05T10:00:00Z")])])
    deps.fetch_ecb_history = fake_history([])
    workbook = build_workbook(tmp / "holdings-ZZ9999.xlsx")
    body = client.post("/api/refresh", headers=LOCAL, files={**upload(workbook), **ledger_upload()}).json()
    steps = {s["step"]: s for s in body["steps"]}
    assert [s["step"] for s in body["steps"]] == ["zerodha", "trading212", "fx", "cashflows", "saved"]
    assert steps["cashflows"]["status"] == "ok"
    assert "Trading 212:" in steps["cashflows"]["detail"] and "Zerodha:" in steps["cashflows"]["detail"]


def test_cashflow_step_warns_when_not_complete(client, env):
    response = client.post("/api/refresh", headers=LOCAL, data={"skip_zerodha": "true"})
    step = next(s for s in response.json()["steps"] if s["step"] == "cashflows")
    assert step["status"] == "warning"


def test_ledger_upload_requires_write_header(client, env):
    assert client.post("/api/refresh", files=ledger_upload()).status_code == 403
    evil = {"x-portfolyzer": "1", "origin": "https://evil.example"}
    assert client.post("/api/refresh", headers=evil, files=ledger_upload()).status_code == 403


def test_precheck_allows_a_near_max_holdings_file_plus_a_ledger(client, env, monkeypatch):
    _, tmp = env
    workbook = build_workbook(tmp / "holdings-ZZ9999.xlsx")
    monkeypatch.setattr(refresh_api, "MAX_UPLOAD_BYTES", len(workbook.read_bytes()))
    monkeypatch.setattr(refresh_api, "MAX_LEDGER_BYTES", 300_000)
    body = LEDGER + b"\n" * 200_000  # bigger than the old 64 KB slack, within the ledger cap
    response = client.post("/api/refresh", headers=LOCAL, files={**upload(workbook), **ledger_upload(body=body)})
    assert response.status_code != 413, response.text
