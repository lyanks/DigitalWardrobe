"""Feature switches (app/features.py, FEATURES_OFF in config.py).

The other tests run with every feature on (TestConfig). These switch the
"later" features off, the way the real site runs, and check that their
pages are gone and their buttons hidden, while the rest still works.
"""
import importlib

import pytest

import config
from app import create_app
from app.features import FEATURES
from config import Config, TestConfig
from tests.conftest import make_image, register
from tests.test_items import add_item, get_item

LATER = {"google_login", "guest_mode", "photo_editor", "ai_details", "shop_autofill",
         "suggest_look", "ideas", "pin_ai", "trips", "data_export"}


@pytest.fixture
def site(app):
    """The app as the real site runs it: the "later" features switched off."""
    app.config["FEATURES_OFF"] = set(LATER)
    return app


def page(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.get_data(as_text=True)


# ---------- the list in config.py ----------

def test_the_site_switches_off_exactly_the_later_features(monkeypatch):
    monkeypatch.delenv("FEATURES_ON", raising=False)
    assert importlib.reload(config).Config.FEATURES_OFF == LATER
    assert LATER <= set(FEATURES)


def test_features_on_in_env_switches_some_back_on(monkeypatch):
    monkeypatch.setenv("FEATURES_ON", "trips, ideas")
    try:
        off = importlib.reload(config).Config.FEATURES_OFF
    finally:
        monkeypatch.delenv("FEATURES_ON")
        importlib.reload(config)
    assert "trips" not in off and "ideas" not in off
    assert "guest_mode" in off


def test_a_misspelt_feature_stops_the_app():
    class Cfg(TestConfig):
        FEATURES_OFF = {"tripz"}
    with pytest.raises(RuntimeError, match="tripz"):
        create_app(Cfg)


def test_tests_run_with_everything_on():
    assert TestConfig.FEATURES_OFF == set()
    assert Config.FEATURES_OFF  # and the real site has some off


# ---------- switched off: the pages are gone ----------

def test_pages_of_switched_off_features_are_404(site, client):
    register(client)
    for url in ["/trips", "/ideas", "/outfits/suggest", "/profile/export", "/login/google"]:
        assert client.get(url).status_code == 404, url
    for url in ["/outfits/suggest/wear", "/outfits/suggest/skip", "/api/fetch-product",
                "/api/photos/cutout", "/api/photos/details", "/ideas/1/suggest"]:
        assert client.post(url).status_code == 404, url


def test_no_new_guest_visits(site, client):
    assert client.post("/guest").status_code == 404
    # Someone already inside a guest visit can still leave it.
    assert client.post("/guest/leave").status_code == 302


# ---------- switched off: the buttons are hidden ----------

def test_landing_and_login_have_no_guest_or_google_buttons(site, client):
    for url in ["/", "/login", "/register", "/tutorial"]:
        html = page(client, url)
        assert "Try it as a guest" not in html, url
        assert "Continue with Google" not in html, url
    assert "Just looking?" not in page(client, "/login")
    assert "No invite code?" not in page(client, "/register")


def test_menu_and_pages_hide_the_links(site, client):
    register(client)
    assert 'href="/ideas"' not in page(client, "/")
    assert "Suggest a look" not in page(client, "/outfits")
    assert "Pack a suitcase" not in page(client, "/planner")
    profile = page(client, "/profile")
    assert "Download my data" not in profile
    assert "For outfit suggestions" not in profile
    assert "Pack a suitcase" not in page(client, "/tutorial")


def test_item_form_has_no_photo_editor_or_ai(site, client):
    register(client)
    html = page(client, "/items/new")
    assert "photo_review.js" not in html
    assert "photo-review" not in html
    assert "data-details-url" not in html


def test_item_form_still_shows_the_picked_photo(site, client):
    """Without the editor a small script shows the photo, not just its name."""
    register(client)
    html = page(client, "/items/new")
    assert "photo_preview.js" in html
    assert "data-photo-preview" in html


def test_wish_form_keeps_the_link_field_but_not_autofill(site, client):
    register(client)
    html = page(client, "/items/wishlist/new")
    assert 'name="shop_url"' in html
    assert "Fill in from link" not in html
    assert "autofill.js" not in html


# ---------- switched off: the rest still works ----------

def test_core_pages_still_work(site, client):
    register(client)
    for url in ["/", "/items", "/items/wishlist", "/outfits", "/outfits/new",
                "/planner", "/planner/log", "/stats", "/profile", "/feedback", "/tutorial"]:
        page(client, url)


def test_plain_background_removal_stays_without_the_editor(site, client):
    register(client)
    assert "Remove a plain background" in page(client, "/items/new")
    add_item(client, name="Red top", photo=make_image(), remove_background="y")
    assert get_item("Red top").image_path


# ---------- switched on again ----------

def test_switching_a_feature_back_on_brings_it_back(site, client):
    register(client)
    site.config["FEATURES_OFF"] = LATER - {"trips"}
    assert client.get("/trips").status_code == 200
    assert "Pack a suitcase" in page(client, "/planner")
