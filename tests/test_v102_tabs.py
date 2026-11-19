"""Version 1.02: asset, unit and PM schedule detail pages are organized in tabs."""
from sqlalchemy import select

from app.models import Asset, PMSchedule, Unit
from tests.test_routes import login_as
from tests.test_v013 import _unit


def _assert_tabbed(page: str, tabs: list[str]):
    assert 'data-tabs' in page
    for tab in tabs:
        assert f'href="#tab-{tab}"' in page and f'id="tab-{tab}"' in page


def test_asset_page_has_tabs(app, db, people):
    asset = db.scalars(select(Asset)).first()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get(f"/assets/{asset.id}").get_data(as_text=True)
    _assert_tabbed(page, ["overview", "work", "maintenance", "documents", "costs"])
    assert "open</span>" in page or "open</" in page  # status line shows the open count


def test_unit_page_has_tabs(app, db, people):
    unit = _unit(db)
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get(f"/units/{unit.id}").get_data(as_text=True)
    _assert_tabbed(page, ["overview", "assets", "work", "documents", "costs"])


def test_pm_page_has_tabs_and_keeps_the_edit_form(app, db, people):
    schedule = db.scalars(select(PMSchedule)).first()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get(f"/pm/{schedule.id}").get_data(as_text=True)
    _assert_tabbed(page, ["schedule", "work", "documents"])
    assert "Save schedule" in page


def test_tabs_work_for_a_viewer_too(app, db, people):
    unit = _unit(db)
    client = app.test_client()
    login_as(client, people["viewer"])
    page = client.get(f"/units/{unit.id}").get_data(as_text=True)
    _assert_tabbed(page, ["overview", "assets", "work"])
