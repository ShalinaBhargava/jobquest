"""Point every test at a throwaway database and a credential-free config.

The env vars must be set before `jobquest` is imported, because config.DATA_DIR and
db.DB_PATH are resolved at import time - otherwise a test could write to the real data.
"""
import os
import tempfile
from pathlib import Path

import pytest

_SCRATCH = Path(tempfile.mkdtemp(prefix="jobquest-test-"))
os.environ["JOBQUEST_DATA_DIR"] = str(_SCRATCH)
os.environ["JOBQUEST_SECRETS"] = str(_SCRATCH / "no-secrets.json")

from fastapi.testclient import TestClient  # noqa: E402

from jobquest import config, db, server  # noqa: E402

LOOPBACK = ("127.0.0.1", 50000)
PHONE = ("192.168.1.50", 40000)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "jobquest.db")
    monkeypatch.setattr(db, "_initialised", False)
    db.init()
    return tmp_path


@pytest.fixture()
def client(fresh_db):
    with TestClient(server.app, client=LOOPBACK) as c:
        yield c


@pytest.fixture()
def phone_client(fresh_db):
    with TestClient(server.app, client=PHONE) as c:
        yield c


@pytest.fixture()
def api_token(monkeypatch):
    real_get = config.get

    def fake_get(dotted, default=None):
        return "s3cret" if dotted == "server.api_token" else real_get(dotted, default)

    monkeypatch.setattr(config, "get", fake_get)
    return "s3cret"
