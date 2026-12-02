import os
from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine

from portfolyzer import models  # noqa: F401  (registers tables on SQLModel.metadata)

# Default: backend/portfolio.db, independent of the current working directory.
# Override with PORTFOLYZER_DB (e.g. a temp file in tests).
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "portfolio.db"
DB_PATH = Path(os.environ.get("PORTFOLYZER_DB", DEFAULT_DB_PATH))

# SQL echo stays off: it would print financial rows to the console/logs.
# Set PORTFOLYZER_SQL_ECHO=1 for local debugging only.
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    echo=os.environ.get("PORTFOLYZER_SQL_ECHO") == "1",
)


def create_db_and_tables(bind=engine):
    SQLModel.metadata.create_all(bind)


def get_session():
    with Session(engine) as session:
        yield session
