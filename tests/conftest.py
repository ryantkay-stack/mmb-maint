import datetime as dt

import pytest

from app import create_app
from app.models import Base, User
from app.seed import seed_demo

TODAY = dt.date(2026, 10, 19)


@pytest.fixture
def app(tmp_path):
    application = create_app({
        "TESTING": True,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'test.db'}",
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "SECRET_KEY": "test",
        "DEV_SWITCHER": True,  # tests sign in as a chosen person through the development switcher
    })
    Base.metadata.create_all(application.extensions["engine"])
    with application.extensions["session_factory"]() as db:
        seed_demo(db, today=TODAY)
    return application


@pytest.fixture
def db(app):
    session = app.extensions["session_factory"]()
    yield session
    session.close()


@pytest.fixture
def people(db):
    """Return the seeded placeholder users by role."""
    users = {u.display_name: u for u in db.query(User).all()}
    return {
        "admin": users["Site Administrator"],
        "manager": users["Property manager (placeholder)"],
        "hvac": users["HVAC technician (placeholder)"],
        "maint": users["Maintenance technician (placeholder)"],
        "viewer": users["Viewer (placeholder)"],
    }
