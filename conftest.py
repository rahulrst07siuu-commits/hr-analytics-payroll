import logging
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
logging.disable(logging.CRITICAL)

ADMIN = {"username": "admin", "role": "Administrator", "full_name": "Admin", "must_change_password": False}


@pytest.fixture()
def datadir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("PAIS_DATA_DIR", str(d))
    monkeypatch.setenv("PAIS_SECRET_KEY", "unit-test-secret")
    yield d
    import pais_db as db
    db.dispose_engine()


@pytest.fixture()
def engine(datadir):
    import pais_services as services
    eng, _ = services.init_system()
    return eng


@pytest.fixture()
def admin():
    return dict(ADMIN)


@pytest.fixture(scope="session")
def sample_frames():
    import pais_sample_data as sample_data
    return sample_data.generate(dirty=False)


@pytest.fixture()
def loaded(engine, admin):
    """Engine with the (clean) sample dataset imported through the real pipeline and the audit executed."""
    import pais_services as services
    services.load_sample(engine, admin, dirty=False)
    services.run_audit(engine, admin)
    return engine
