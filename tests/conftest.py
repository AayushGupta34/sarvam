"""Point the API at a throwaway SQLite database before it is imported."""
import os
import tempfile
from pathlib import Path

_scratch = Path(tempfile.mkdtemp(prefix="ems-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_scratch / 'test.db').as_posix()}"
