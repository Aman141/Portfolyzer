import pytest

from portfolyzer import __main__ as cli
from portfolyzer.config import ConfigError, read_env_file, require
from portfolyzer.sources.trading212 import archive_raw
from tests.trading212_fixture import raw


def test_env_file_parsing(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\nT212_API_KEY=abc123\nexport T212_API_SECRET='s3cr=et'\nQUOTED=\"x y\"\nnot a line\n",
        encoding="utf-8",
    )
    assert read_env_file(env) == {"T212_API_KEY": "abc123", "T212_API_SECRET": "s3cr=et", "QUOTED": "x y"}


def test_environment_overrides_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("T212_API_KEY=from-file\n")
    monkeypatch.setenv("T212_API_KEY", "from-env")
    assert require("T212_API_KEY", env_file=env) == {"T212_API_KEY": "from-env"}


def test_missing_values_are_named_not_shown(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    monkeypatch.delenv("T212_API_SECRET", raising=False)
    env = tmp_path / ".env"
    env.write_text("T21_API_KEY=typo-value\n")
    with pytest.raises(ConfigError) as info:
        require("T212_API_KEY", "T212_API_SECRET", env_file=env)
    assert "T212_API_KEY, T212_API_SECRET" in str(info.value)
    assert "typo-value" not in str(info.value)


def test_cli_parses_an_archive(tmp_path, capsys):
    directory = archive_raw(raw(), tmp_path / "trading212")
    assert cli.main(["t212-fetch", "--from-archive", str(directory)]) == 0
    out = capsys.readouterr().out
    assert "Trading 212 (EUR account): 4 positions, cash 2500 EUR" in out


def test_cli_reports_errors_without_traceback(tmp_path, capsys):
    assert cli.main(["t212-fetch", "--from-archive", str(tmp_path / "missing")]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_rebuild_cli_with_several_archives(tmp_path, monkeypatch, capsys):
    # Regression: printing after the session closed crashed with DetachedInstanceError (2+ archives).
    from datetime import date, datetime, timezone

    from sqlmodel import Session

    from portfolyzer.db import engine
    from portfolyzer.refresh import refresh
    from tests.ecb_fixture import ecb_csv
    from tests.zerodha_console_fixture import build_workbook

    for as_of in (date(2026, 11, 27), date(2026, 11, 30)):
        with Session(engine) as session:
            refresh(
                session, raw_root=tmp_path / "raw", as_of=as_of, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
                t212_client=None, zerodha_file=build_workbook(tmp_path / "h.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
            )
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    assert cli.main(["rebuild"]) == 0
    out = capsys.readouterr().out
    assert "rebuilt 2026-11-27" in out and "rebuilt 2026-11-30" in out and "2 snapshot(s) rebuilt" in out
