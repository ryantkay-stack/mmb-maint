"""Installable web app: the manifest, icons and home-screen tags that Safari uses on iPhone."""
import json

import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app({"TESTING": True, "DATABASE_URL": f"sqlite:///{tmp_path / 'pwa.db'}",
                      "UPLOAD_FOLDER": str(tmp_path / "uploads"), "SECRET_KEY": "s" * 40})
    return app.test_client()


def test_manifest_is_public_and_valid_json(client):
    resp = client.get("/static/manifest.webmanifest")
    assert resp.status_code == 200
    assert resp.mimetype == "application/manifest+json"
    data = json.loads(resp.data)
    assert data["display"] == "standalone"
    assert data["start_url"] == "/" and data["scope"] == "/"
    assert data["theme_color"] == "#4b5721"
    sizes = {icon["sizes"] for icon in data["icons"]}
    assert {"192x192", "512x512"} <= sizes


def test_every_icon_in_manifest_is_served(client):
    data = json.loads(client.get("/static/manifest.webmanifest").data)
    for icon in data["icons"]:
        path = icon["src"]
        assert path.startswith("/static/")
        assert client.get(path).status_code == 200, path
    assert client.get("/static/icons/apple-touch-icon-180.png").status_code == 200


def test_sign_in_page_links_manifest_and_home_screen_tags(client):
    page = client.get("/login").get_data(as_text=True)
    assert 'rel="manifest"' in page and "manifest.webmanifest" in page
    assert 'name="apple-mobile-web-app-capable" content="yes"' in page
    assert 'rel="apple-touch-icon"' in page and "apple-touch-icon-180.png" in page
    assert 'name="theme-color" content="#4b5721"' in page
