"""Hosted installs without Microsoft sign-in: first sign-in set up with a setup code, and the safety settings."""
import datetime as dt

import pytest

from app import create_app
from app.models import Base, User
from app.routes import _failures
from app.seed import seed_demo

TODAY = dt.date(2026, 10, 19)
SECRET = "s" * 40
CODE = "setup-code-of-16-plus-chars"
HTTPS = {"base_url": "https://maint.example.test"}


def make_app(tmp_path, **extra):
    config = {
        "TESTING": True,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'hosted.db'}",
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "SECRET_KEY": SECRET,
        "HOSTED": True,
        "DEV_SWITCHER": False,
    }
    config.update(extra)
    application = create_app(config)
    Base.metadata.create_all(application.extensions["engine"])
    with application.extensions["session_factory"]() as db:
        seed_demo(db, today=TODAY)
    return application


@pytest.fixture(autouse=True)
def clear_lockouts():
    _failures.clear()
    yield
    _failures.clear()


@pytest.fixture
def hosted(tmp_path):
    return make_app(tmp_path, SETUP_CODE=CODE)


def first_user_id(app):
    with app.extensions["session_factory"]() as db:
        return db.query(User).filter(User.active.is_(True)).order_by(User.display_name).first().id


def passwords_set(app):
    with app.extensions["session_factory"]() as db:
        return db.query(User).filter(User.password_hash.is_not(None)).count()


def test_hosted_first_run_shows_setup_code_field(hosted):
    page = hosted.test_client().get("/login", **HTTPS).get_data(as_text=True)
    assert 'name="setup_code"' in page
    assert "Set up sign-in" in page


def test_hosted_without_setup_code_offers_no_setup(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    page = client.get("/login", **HTTPS).get_data(as_text=True)
    assert "MMB_SETUP_CODE" in page
    assert 'name="setup_code"' not in page
    uid = first_user_id(app)
    client.post("/login", data={"user_id": uid, "login_name": "siteadmin", "password": "longenough1",
                                "confirm": "longenough1", "setup_code": CODE}, **HTTPS)
    assert passwords_set(app) == 0


def test_wrong_setup_code_sets_nothing(hosted):
    client = hosted.test_client()
    resp = client.post("/login", data={"user_id": first_user_id(hosted), "login_name": "siteadmin",
                                       "password": "longenough1", "confirm": "longenough1",
                                       "setup_code": "not-the-code"}, **HTTPS)
    assert b"The setup code is not right." in resp.data
    assert passwords_set(hosted) == 0


def test_right_setup_code_creates_first_sign_in_then_closes(hosted):
    client = hosted.test_client()
    uid = first_user_id(hosted)
    client.post("/login", data={"user_id": uid, "login_name": "siteadmin", "password": "longenough1",
                                "confirm": "longenough1", "setup_code": CODE}, **HTTPS)
    assert passwords_set(hosted) == 1
    page = client.get("/login", **HTTPS).get_data(as_text=True)
    assert 'name="setup_code"' not in page  # setup is closed once any password exists
    resp = client.post("/login", data={"login_name": "siteadmin", "password": "longenough1"}, **HTTPS)
    assert resp.status_code == 302


def test_wrong_codes_lock_setup_even_with_right_code(hosted):
    client = hosted.test_client()
    uid = first_user_id(hosted)
    for _ in range(5):
        client.post("/login", data={"user_id": uid, "login_name": "siteadmin", "password": "longenough1",
                                    "confirm": "longenough1", "setup_code": "wrong"}, **HTTPS)
    resp = client.post("/login", data={"user_id": uid, "login_name": "siteadmin", "password": "longenough1",
                                       "confirm": "longenough1", "setup_code": CODE}, **HTTPS)
    assert b"Too many wrong setup codes" in resp.data
    assert passwords_set(hosted) == 0


def test_local_first_run_still_refused_from_other_addresses(tmp_path):
    app = make_app(tmp_path, HOSTED=False, SETUP_CODE="")
    client = app.test_client()
    resp = client.get("/login", environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert resp.status_code == 403
    resp = client.get("/login", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert resp.status_code == 200


def test_hosted_cookies_are_secure_and_short_lived(hosted):
    assert hosted.config["SESSION_COOKIE_SECURE"] is True
    assert hosted.config["SESSION_COOKIE_HTTPONLY"] is True
    assert hosted.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 8 * 3600


def test_hosted_refuses_default_or_short_secret(tmp_path):
    with pytest.raises(RuntimeError):
        create_app({"DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}", "UPLOAD_FOLDER": str(tmp_path / "u"),
                    "SECRET_KEY": "dev-only-change-me", "HOSTED": True})
    with pytest.raises(RuntimeError):
        create_app({"DATABASE_URL": f"sqlite:///{tmp_path / 'y.db'}", "UPLOAD_FOLDER": str(tmp_path / "u2"),
                    "SECRET_KEY": "short", "HOSTED": True})


def test_setup_code_must_be_long_enough(tmp_path):
    with pytest.raises(RuntimeError):
        make_app(tmp_path, SETUP_CODE="too-short")


def test_empty_database_setup_creates_first_administrator(tmp_path):
    app = make_app(tmp_path, SETUP_CODE=CODE)
    with app.extensions["session_factory"]() as db:
        db.query(User).delete()
        db.commit()
    client = app.test_client()
    page = client.get("/login", **HTTPS).get_data(as_text=True)
    assert 'name="display_name"' in page and 'name="user_id"' not in page
    client.post("/login", data={"display_name": "Site Administrator", "login_name": "siteadmin", "password": "longenough1",
                                "confirm": "longenough1", "setup_code": CODE}, **HTTPS)
    with app.extensions["session_factory"]() as db:
        admin = db.query(User).filter(User.login_name == "siteadmin").one()
        assert admin.role == "Administrator" and admin.password_hash
    resp = client.post("/login", data={"login_name": "siteadmin", "password": "longenough1"}, **HTTPS)
    assert resp.status_code == 302
