"""Self-service sign-up: first user becomes Administrator, later users wait for approval."""
import pytest

import pais_db as db
import pais_services as services


@pytest.fixture()
def empty(datadir):
    eng, _ = services.init_system(seed_accounts=False)
    return eng


def test_first_registration_is_active_administrator(empty):
    err, _ = services.register_user(empty, "Boss", "Boss P", "HR", "StrongPass123")
    assert err is None
    user, e = services.authenticate(empty, "boss", "StrongPass123")
    assert user and user["role"] == "Administrator"


def test_later_registration_is_pending_until_approved(empty):
    services.register_user(empty, "boss", "Boss P", "HR", "StrongPass123")
    err, msg = services.register_user(empty, "asha", "Asha K", "Finance", "StrongPass123")
    assert err is None and "approve" in msg
    user, e = services.authenticate(empty, "asha", "StrongPass123")
    assert user is None and "awaiting" in e
    user, e = services.authenticate(empty, "asha", "wrong")
    assert user is None and "Invalid" in e  # does not reveal pending status without the password
    admin, _ = services.authenticate(empty, "boss", "StrongPass123")
    assert list(services.list_pending(empty)["username"]) == ["asha"]
    assert services.review_signup(empty, admin, "asha", True, "Auditor") is None
    user, e = services.authenticate(empty, "asha", "StrongPass123")
    assert user and user["role"] == "Auditor"


def test_rejected_user_cannot_sign_in(empty):
    services.register_user(empty, "boss", "Boss P", "HR", "StrongPass123")
    services.register_user(empty, "raj", "Raj", "HR", "StrongPass123")
    admin, _ = services.authenticate(empty, "boss", "StrongPass123")
    assert services.review_signup(empty, admin, "raj", False) is None
    user, e = services.authenticate(empty, "raj", "StrongPass123")
    assert user is None and "declined" in e


def test_non_admin_cannot_review(empty):
    services.register_user(empty, "boss", "Boss P", "HR", "StrongPass123")
    services.register_user(empty, "raj", "Raj", "HR", "StrongPass123")
    with pytest.raises(Exception):
        services.review_signup(empty, {"username": "x", "role": "HR"}, "raj", True)


def test_validation(empty):
    services.register_user(empty, "boss", "Boss P", "HR", "StrongPass123")
    assert services.register_user(empty, "boss", "Dup", "HR", "StrongPass123")[0]
    assert services.register_user(empty, "x y", "Bad", "HR", "StrongPass123")[0]
    assert services.register_user(empty, "weak", "Weak", "HR", "short")[0]
    assert services.register_user(empty, "newbie", "N", "Nonsense", "StrongPass123")[0]
    assert services.register_user(empty, "noname", "", "HR", "StrongPass123")[0]


def test_old_database_gets_status_column(datadir):
    from sqlalchemy import text
    eng = db.get_engine()
    with eng.begin() as con:
        con.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE NOT NULL, full_name VARCHAR(128), role VARCHAR(32) NOT NULL, "
                         "password_hash VARCHAR(256) NOT NULL, active BOOLEAN, must_change_password BOOLEAN, failed_attempts INTEGER, locked_until DATETIME, created_at DATETIME, last_login DATETIME)"))
    db.init_db(eng)
    with eng.connect() as con:
        assert "status" in [r[1] for r in con.execute(text("PRAGMA table_info(users)"))]
