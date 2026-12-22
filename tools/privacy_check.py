"""Block real portfolio data and secrets from entering Git.

The forbidden values are derived at run time from the private files themselves
(`data/**` broker exports and API responses, plus the values in `.env`), so the
list never has to be written down anywhere in the repo.

Usage (run with backend/venv/bin/python, which has openpyxl):
  privacy_check.py --staged          # pre-commit: lines added in the index
  privacy_check.py --range A..B      # pre-push: every commit in the range
  privacy_check.py --unpushed        # all commits not on any remote

Exit code 0 = clean, 1 = findings, 2 = could not run. Bypass a false positive
once with `git commit --no-verify` / `git push --no-verify`.
"""

import argparse
import csv
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
ENV_FILE = REPO / ".env"
STRATEGY_FILE = REPO / "config" / "strategy.yaml"

ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Za-z0-9&._-]{2,23}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
LONG_DIGITS_RE = re.compile(r"\b\d{9,}\b")  # bank / UPI / settlement references
LONG_HEX_RE = re.compile(r"\b[0-9a-f]{20,}\b")
CLIENT_ID_RE = re.compile(r"^(?:holdings|ledger|tradebook|pnl)-([A-Za-z0-9]{4,})\.")

# Column headers, labels and enum values that appear in broker files but are not personal.
GENERIC = {
    "Symbol", "ISIN", "Sector", "Summary", "Client ID", "Invested Value", "Present Value",
    "Unrealized P&L", "Unrealized P&L Pct.", "Unrealize P&L Pct.", "Quantity Available",
    "Quantity Discrepant", "Quantity Long Term", "Quantity Pledged (Margin)", "Quantity Pledged (Loan)",
    "Average Price", "Previous Closing Price", "Instrument Type", "ETF", "STOCK", "ENERGY",
    "BUILDING MATERIALS", "FINANCIAL SERVICES", "Opening Balance", "Closing Balance",
    "Bank Receipts", "Bank Payments", "Book Voucher", "Journal Entry", "NSE-EQ - Z",
    # Trading 212 transaction types: API vocabulary, not the owner's data.
    "DEPOSIT", "WITHDRAW", "TRANSFER", "INTEREST_ON_FREE_CASH",
    # Words the app itself uses as headings; an asset with that name is not identifying.
    "Emergency fund",
}

# Paths that must never be committed, even with `git add -f`.
FORBIDDEN_PATHS = [
    re.compile(p)
    for p in (
        r"(^|/)\.env(\..*)?$", r"^data/", r"\.db$", r"\.db-journal$", r"^config/(?!.*\.example\.yaml$).*\.ya?ml$",
        r"(^|/)(holdings|ledger|tradebook|pnl)-[^/]*\.(csv|xlsx)$",
    )
]
ALLOWED_PATHS = {".env.example"}

# Folders under data/ that hold public reference data (not personal), e.g. ECB FX rates.
PUBLIC_DATA_DIRS = {"fx", "markets", "etf", "benchmarks"}


def private_tokens() -> dict[str, str]:
    """token -> label (labels never reveal secret values)."""
    tokens: dict[str, str] = {}

    for key, value in _env_values().items():
        if len(value) >= 8:
            tokens[value] = f"<value of {key} from .env>"

    if DATA.is_dir():
        for path in sorted(DATA.rglob("*")):
            if not path.is_file() or PUBLIC_DATA_DIRS & set(path.relative_to(DATA).parts[:-1]):
                continue
            if match := CLIENT_ID_RE.match(path.name):
                tokens[match.group(1)] = match.group(1)
            try:
                if path.suffix == ".xlsx":
                    values = _xlsx_values(path)
                elif path.suffix == ".csv":
                    values = _csv_values(path)
                elif path.suffix in (".json", ".yaml", ".yml"):
                    if path.suffix == ".json":
                        loaded = json.loads(path.read_text(encoding="utf-8"))
                    else:
                        import yaml

                        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
                    # The decision journal holds free text; only its identifiers are private tokens.
                    in_strategy = path.relative_to(DATA).parts[0] == "strategy"
                    values = _strategy_identifiers(loaded) if in_strategy else _json_values(loaded)
                else:
                    continue
            except Exception as exc:  # an unreadable file must not silently weaken the check
                try:
                    shown = path.relative_to(REPO)
                except ValueError:
                    shown = path
                raise SystemExit(f"privacy-check: cannot read {shown} ({exc}); fix or move it")
            for value in values:
                for token in _tokens_from(value):
                    tokens.setdefault(token, token)

    if STRATEGY_FILE.is_file():
        try:
            import yaml

            strategy = yaml.safe_load(STRATEGY_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            try:
                shown = STRATEGY_FILE.relative_to(REPO)
            except ValueError:
                shown = STRATEGY_FILE
            raise SystemExit(f"privacy-check: cannot read {shown} ({exc}); fix or move it")
        for value in _strategy_identifiers(strategy):
            for token in _tokens_from(value):
                tokens.setdefault(token, token)
    return tokens


def _env_values() -> dict[str, str]:
    if not ENV_FILE.is_file():
        return {}
    values = {}
    for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$", line)
        if match and not line.lstrip().startswith("#"):
            values[match.group(1)] = match.group(2).strip("'\"")
    return values


def _xlsx_values(path):
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(values_only=True):
            yield from (v for v in row if v is not None)


def _csv_values(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle)
        next(rows, None)  # header row: column names are not personal
        for row in rows:
            yield from row


def _json_values(obj):
    if isinstance(obj, dict):
        for value in obj.values():
            yield from _json_values(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _json_values(value)
    elif obj is not None and not isinstance(obj, (bool, datetime.date)):
        yield obj  # YAML dates are skipped, as date strings are


STRATEGY_ID_KEYS = {"instrument", "name", "isin", "symbol"}


def _strategy_identifiers(obj):
    """Identifiers only (names, ISINs, symbols); free text such as reasons and theses is not private."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in STRATEGY_ID_KEYS and isinstance(value, str):
                yield value
            elif key == "theses" and isinstance(value, dict):
                yield from (k for k in value if isinstance(k, str))
            else:
                yield from _strategy_identifiers(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _strategy_identifiers(value)


def _tokens_from(value):
    if isinstance(value, (int, float)):
        text = repr(value)
        if text.endswith(".0"):
            text = text[:-2]
        digits = sum(c.isdigit() for c in text)
        # Distinctive amounts/quantities/ids only: small or round numbers collide with ordinary code.
        if ("." in text and digits >= 5) or (digits >= 6):
            yield text.lstrip("-")
        return
    text = str(value).strip()
    if not text or text in GENERIC or DATE_RE.match(text):
        return
    yield from ISIN_RE.findall(text)
    yield from LONG_DIGITS_RE.findall(text)
    yield from LONG_HEX_RE.findall(text)
    if _numeric(text):
        yield from _tokens_from(float(text)) if "." in text else _tokens_from(int(text))
    elif SYMBOL_RE.match(text) and any(c.isalpha() for c in text) and len(text) >= 4:
        yield text  # tickers / Zerodha symbols
    elif len(text) >= 8 and " " in text and len(text) <= 80 and not any(c.isdigit() for c in text):
        yield text  # instrument names such as "Some Company Inc"


def _numeric(text):
    try:
        float(text)
        return True
    except ValueError:
        return False


# --- git ----------------------------------------------------------------------------


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout


def _added_lines(patch: str):
    """Yield (location, path, line) for every added line in a unified diff / git log -p output."""
    commit, path, line_no = None, None, 0
    for line in patch.splitlines():
        if line.startswith("commit:"):
            commit = line.split(":", 1)[1][:8]
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            line_no = int(match.group(1)) - 1 if match else 0
        elif line.startswith("+") and path:
            line_no += 1
            prefix = f"{commit} " if commit else ""
            yield f"{prefix}{path}:{line_no}", path, line[1:]
        elif not line.startswith("-") and path:
            line_no += 1


def _new_paths(patch: str):
    for line in patch.splitlines():
        if line.startswith("+++ b/"):
            yield line[6:]


def check(patch: str, tokens: dict[str, str]) -> list[str]:
    findings = []
    for path in sorted(set(_new_paths(patch))):
        if path not in ALLOWED_PATHS and any(p.search(path) for p in FORBIDDEN_PATHS):
            findings.append(f"{path}: private file must not be committed")
    ordered = sorted(tokens.items(), key=lambda kv: -len(kv[0]))
    for location, path, line in _added_lines(patch):
        if path == "tools/privacy_check.py":
            continue
        for token, label in ordered:
            if token in line:
                findings.append(f"{location}: contains {label!r}")
                break
    return findings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="check lines added in the index (pre-commit)")
    mode.add_argument("--range", metavar="A..B", help="check every commit in a revision range (pre-push)")
    mode.add_argument(
        "--unpushed", nargs="?", const="HEAD", metavar="REV",
        help="check every commit reachable from REV (default HEAD) that is not on any remote",
    )
    args = parser.parse_args(argv)

    try:
        if args.staged:
            patch = _git("diff", "--cached", "--no-color", "--unified=0", "--no-ext-diff")
        else:
            revs = [args.range] if args.range else [args.unpushed, "--not", "--remotes"]
            patch = _git("log", "-p", "--no-color", "--unified=0", "--format=commit:%H", *revs)
    except subprocess.CalledProcessError as exc:
        print(f"privacy-check: git failed: {exc.stderr.strip()}", file=sys.stderr)
        return 2

    tokens = private_tokens()
    findings = check(patch, tokens)
    if findings:
        print("privacy-check: BLOCKED. Real portfolio data or secrets found:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "Replace them with synthetic values. If one is a genuine false positive, "
            "bypass once with --no-verify.",
            file=sys.stderr,
        )
        return 1
    print(f"privacy-check: clean ({len(tokens)} private values checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
