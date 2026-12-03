"""Local configuration: repo paths and secrets from the repo-root ``.env``.

Process environment variables take precedence over ``.env``. Secret values are
never included in error messages or reprs.
"""

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env"
RAW_DIR = REPO_ROOT / "data" / "raw"
INBOX_DIR = REPO_ROOT / "data" / "inbox"

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class ConfigError(RuntimeError):
    pass


def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """Minimal KEY=VALUE parser: comments, blank lines, `export`, and single or
    double quotes are supported; no interpolation."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _LINE.match(line)
        if not match:
            continue
        key, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


def require(*names: str, env_file: Path = ENV_FILE) -> dict[str, str]:
    file_values = read_env_file(env_file)
    result, missing = {}, []
    for name in names:
        value = os.environ.get(name) or file_values.get(name)
        if value:
            result[name] = value
        else:
            missing.append(name)
    if missing:
        raise ConfigError(f"missing {', '.join(missing)}: set it in {env_file} (gitignored) or the environment")
    return result
