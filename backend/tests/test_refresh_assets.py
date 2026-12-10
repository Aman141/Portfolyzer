"""M16: refresh archives the hand-kept asset file; an assets-only refresh carries both accounts."""

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlmodel import select

from portfolyzer.models import FxRate
from portfolyzer.refresh import RefreshError, rebuild
from tests.ecb_fixture import DEFAULT, ecb_csv
from tests.test_refresh import AS_OF, NOW, fake_ecb, run, session, snapshot_rows, zerodha_file  # noqa: F401

ASSETS = b"""assets:
  - {name: Savings, kind: cash, currency: EUR, value: 1000, as_of: 2026-11-01}
"""


@pytest.fixture(autouse=True)
def _zerodha_export(zerodha_file):  # run() reads it from tmp_path
    return zerodha_file


@pytest.fixture
def assets_file(tmp_path):
    path = tmp_path / "live-assets.yaml"
    path.write_bytes(ASSETS)
    return path


def test_asset_file_is_archived_byte_for_byte(session, tmp_path, assets_file):
    raw = b"# comment kept\r\n" + ASSETS
    assets_file.write_bytes(raw)
    result = run(session, tmp_path, assets_path=assets_file)

    assert (result.raw_dir / "assets" / "assets.yaml").read_bytes() == raw
    assert json.loads((result.raw_dir / "manifest.json").read_text())["assets"] is True


def test_no_asset_file_no_archive(session, tmp_path):
    result = run(session, tmp_path, assets_path=tmp_path / "missing.yaml")

    assert not (result.raw_dir / "assets").exists()
    assert "assets" not in json.loads((result.raw_dir / "manifest.json").read_text())


def test_bad_asset_file_does_not_block_refresh(session, tmp_path, assets_file):
    assets_file.write_bytes(b"assets: [unclosed")
    result = run(session, tmp_path, assets_path=assets_file)

    assert (result.raw_dir / "assets" / "assets.yaml").read_bytes() == b"assets: [unclosed"
    assert result.snapshot.as_of == AS_OF


def test_asset_currency_rate_is_parsed(session, tmp_path, assets_file):
    # JPY is not a standard currency and no holding uses it: it must be requested explicitly.
    assets_file.write_bytes(b"assets:\n  - {name: Yen, kind: cash, currency: JPY, value: 50000, as_of: 2026-11-01}\n")
    requested = []

    def ecb(as_of, needed):
        requested.append(set(needed))
        rates = {d: dict(r) for d, r in DEFAULT.items()}
        if "JPY" in needed:
            for r in rates.values():
                r["JPY"] = "160.0"
        return ecb_csv(rates)

    result = run(session, tmp_path, assets_path=assets_file, fetch_ecb=ecb)
    assert "JPY" in requested[0]
    assert "JPY" in {f.quote for f in session.exec(select(FxRate))}

    rebuild(session, tmp_path / "raw")
    assert "JPY" in {f.quote for f in session.exec(select(FxRate))}
    assert result.raw_dir.name == "2026-11-30"


def test_rebuild_passes_asset_currencies_to_the_rate_parser(session, tmp_path, assets_file):
    # The archived CSV lacks JPY, so only a rebuild that knows the book's currencies warns about it.
    assets_file.write_bytes(b"assets:\n  - {name: Yen, kind: cash, currency: JPY, value: 50000, as_of: 2026-11-01}\n")
    run(session, tmp_path, assets_path=assets_file)  # fake_ecb has no JPY

    built, _ = rebuild(session, tmp_path / "raw")
    assert any("no ECB rate for JPY" in note for note in built[0].notes)


def test_unreadable_asset_file_does_not_block_refresh(session, tmp_path, assets_file, monkeypatch):
    original = Path.read_bytes

    def read_bytes(self):
        if self == assets_file:
            raise PermissionError("denied")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    result = run(session, tmp_path, assets_path=assets_file)

    assert not (result.raw_dir / "assets").exists()
    assert any("live-assets.yaml could not be read" in note for note in result.notes)


def test_assets_only_refresh_carries_both_accounts(session, tmp_path, assets_file):
    run(session, tmp_path)
    day2 = date(2026, 12, 1)
    result = run(
        session, tmp_path, as_of=day2, now=datetime(2026, 12, 1, 15, tzinfo=timezone.utc),
        t212_client=None, zerodha_file=None, assets_path=assets_file,
        fetch_ecb=lambda as_of, needed: ecb_csv({date(2026, 11, 30): DEFAULT[date(2026, 11, 30)]}),
    )

    assert result.carried == {"trading212": "2026-11-30", "zerodha": "2026-11-30"}
    assert (result.snapshot.version_major, result.snapshot.version_minor) == (1, 1)  # minor: nothing was refreshed


def test_both_skipped_without_assets_still_errors(session, tmp_path):
    with pytest.raises(RefreshError, match="nothing to refresh"):
        run(session, tmp_path, t212_client=None, zerodha_file=None, assets_path=tmp_path / "missing.yaml")


@pytest.mark.parametrize("currency", ['"€"', "Indian Rupee"])
def test_malformed_currency_never_reaches_the_fetcher(session, tmp_path, assets_file, currency):
    assets_file.write_bytes(
        f"assets:\n  - {{name: Typo, kind: cash, currency: {currency}, value: 5, as_of: 2026-11-01}}\n".encode()
    )
    requested = []

    def ecb(as_of, needed):
        requested.append(set(needed))
        return fake_ecb(as_of, needed)

    result = run(session, tmp_path, assets_path=assets_file, fetch_ecb=ecb)

    assert result.snapshot.as_of == AS_OF
    assert not any(not c.isascii() or " " in c for c in requested[0])
    from portfolyzer import report
    nw = report.portfolio(session)["net_worth"]
    assert [u["name"] for u in nw["unvalued"]] == ["Typo"]


def test_asset_problems_become_refresh_notes_without_amounts(session, tmp_path, assets_file):
    assets_file.write_bytes(
        b'assets:\n  - {name: Typo, kind: cash, currency: EUR, value: "12,34,567", as_of: 2026-11-01}\n'
    )
    result = run(session, tmp_path, assets_path=assets_file)

    notes = [n for n in result.notes if n.startswith("Assets:")]
    assert len(notes) == 1 and "Typo" in notes[0] and "value" in notes[0]
    assert "34,567" not in notes[0]
    assert "Assets: " in str(result.snapshot.notes)
