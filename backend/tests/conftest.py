import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["COLLECTOR_MODE"] = "mock"
os.environ["LLM_PROVIDER"] = "none"
os.environ["PER_HOST_DELAY_SECONDS"] = "0"
for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "BRAVE_SEARCH_API_KEY"):
    os.environ.pop(k, None)

import pytest  # noqa: E402

from app.db import init_db  # noqa: E402

init_db()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
