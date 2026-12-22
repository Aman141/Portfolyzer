import os
import tempfile
from pathlib import Path

import pytest

# Point the app at a throwaway database before any app module is imported,
# so tests never touch backend/portfolio.db.
_tmpdir = tempfile.mkdtemp(prefix="portfolyzer-test-")
os.environ["PORTFOLYZER_DB"] = str(Path(_tmpdir) / "test.db")
os.environ["PORTFOLYZER_TAGS"] = str(Path(_tmpdir) / "instruments.yaml")  # never the real config
os.environ["PORTFOLYZER_STRATEGY"] = str(Path(_tmpdir) / "strategy.yaml")  # never the real strategy
os.environ["PORTFOLYZER_ASSETS"] = str(Path(_tmpdir) / "assets.yaml")  # never the real asset file
os.environ["PORTFOLYZER_JOURNAL"] = str(Path(_tmpdir) / "reviews")
os.environ["PORTFOLYZER_PLAN"] = str(Path(_tmpdir) / "plan.yaml")  # never the real plan

from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402


@pytest.fixture
def client():
    # base_url: the API only answers to localhost/127.0.0.1 (Host check against DNS rebinding).
    with TestClient(app, base_url="http://localhost") as c:  # context manager runs the lifespan
        yield c
