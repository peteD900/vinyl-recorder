"""Tests for admin authentication, MusicBrainz search API, and wishlist flows."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from vinyl_recorder.config import Config
from vinyl_recorder.web_app import app, get_admin_token


@pytest.fixture
def client(tmp_path):
    """Test client with a temporary test database per test."""
    Config.APP_ENV = "test"
    Config.ADMIN_PASSWORD = "test-secret-password"
    Config.SECRET_KEY = "test-secret-key"
    Config.DB_PATH_TEST = tmp_path / "vinyl_collection_test.db"

    with TestClient(app) as test_client:
        yield test_client


def _auth(client: TestClient):
    client.cookies.set("admin_session", get_admin_token())


def test_public_home(client):
    """Public home is open to all visitors."""
    res = client.get("/")
    assert res.status_code == 200
    assert "Katie's Vinyl Collection" in res.text


def test_admin_redirects_unauthenticated(client):
    """Visiting /admin without login redirects to /login."""
    res = client.get("/admin", follow_redirects=False)
    assert res.status_code == 302
    assert res.headers["location"] == "/login"


def test_login_incorrect_password(client):
    """Logging in with bad password returns 401."""
    res = client.post("/api/login", json={"password": "wrong-password"})
    assert res.status_code == 401


def test_login_success(client):
    """Logging in with correct password sets admin_session cookie."""
    res = client.post("/api/login", json={"password": "test-secret-password"})
    assert res.status_code == 200
    assert "admin_session" in res.cookies


def test_admin_page_shows_search_and_wishlist_only(client):
    """Admin Studio exposes MusicBrainz search and Wishlist without photo upload or recommender."""
    _auth(client)
    res = client.get("/admin")
    assert res.status_code == 200
    assert "Add Album via MusicBrainz" in res.text
    assert "Wishlist" in res.text
    assert "Recommender" not in res.text
    assert "/api/identify" not in res.text
    assert "/api/recommend" not in res.text


def test_removed_endpoints_not_available(client):
    """Photo identification and AI recommender endpoints are removed."""
    _auth(client)
    assert client.post("/api/identify", json={"image": "dummy"}).status_code == 404
    assert client.post("/api/recommend", json={"taste_distance": 5}).status_code == 404


def test_protected_endpoints_reject_unauthenticated(client):
    """Protected API endpoints must reject calls without admin auth."""
    assert client.get("/api/musicbrainz/search?artist=Nirvana").status_code == 401
    assert client.get("/api/musicbrainz/release-group/rg-123").status_code == 401
    assert client.post("/api/albums", json={"artist": "A", "album_title": "B"}).status_code == 401
    assert client.post("/api/to-buy", json={"artist": "A", "album_title": "B"}).status_code == 401


def test_musicbrainz_search_validation_and_duplicate_flag(client):
    """MusicBrainz search validates input and annotates owned albums."""
    _auth(client)

    # Empty search rejected
    empty_res = client.get("/api/musicbrainz/search")
    assert empty_res.status_code == 400

    # Add an owned album so is_duplicate returns True for it
    add_res = client.post(
        "/api/albums",
        json={"artist": "Fleetwood Mac", "album_title": "Rumours", "album_year": "1977"},
    )
    assert add_res.status_code == 200

    mock_fetcher = MagicMock()
    mock_fetcher.search_release_groups.return_value = [
        {
            "release_group_id": "rg-rumours",
            "artist": "Fleetwood Mac",
            "album_title": "Rumours",
            "album_year": "1977",
            "primary_type": "Album",
            "cover_url": "https://coverartarchive.org/release-group/rg-rumours/front-500",
        },
        {
            "release_group_id": "rg-tusk",
            "artist": "Fleetwood Mac",
            "album_title": "Tusk",
            "album_year": "1979",
            "primary_type": "Album",
            "cover_url": "https://coverartarchive.org/release-group/rg-tusk/front-500",
        },
    ]
    client.app.state.cover_fetcher = mock_fetcher

    res = client.get("/api/musicbrainz/search?artist=Fleetwood+Mac")
    assert res.status_code == 200
    results = res.json()["results"]
    assert len(results) == 2
    assert results[0]["is_duplicate"] is True
    assert results[1]["is_duplicate"] is False
    mock_fetcher.search_release_groups.assert_called_once_with(
        artist="Fleetwood Mac", album=""
    )


def test_musicbrainz_release_group_details(client):
    """Release-group detail endpoint returns tracklist and front-500 cover art."""
    _auth(client)

    mock_fetcher = MagicMock()
    mock_fetcher.fetch_release_details.return_value = {
        "release_group_id": "rg-123",
        "release_id": "rel-456",
        "artist": "Pink Floyd",
        "album_title": "Animals",
        "album_year": "1977",
        "cover_image_url": "https://coverartarchive.org/release-group/rg-123/front-500.jpg",
        "tracklist": ["A1 Pigs on the Wing 1", "A2 Dogs"],
    }
    client.app.state.cover_fetcher = mock_fetcher

    res = client.get("/api/musicbrainz/release-group/rg-123")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["tracklist"] == ["A1 Pigs on the Wing 1", "A2 Dogs"]
    assert data["cover_image_url"].endswith("front-500.jpg")
    assert data["is_duplicate"] is False

    # Invalid MBID characters rejected
    bad_res = client.get("/api/musicbrainz/release-group/bad$id")
    assert bad_res.status_code == 400


def test_add_and_delete_album_authenticated(client):
    """Authenticated admin can add and delete an album via the API."""
    _auth(client)

    payload = {
        "artist": "Led Zeppelin",
        "album_title": "Physical Graffiti",
        "album_year": "1975",
        "cover_image_url": "https://example.com/cover.jpg",
        "tracklist": ["1 Custard Pie", "2 The Rover"],
    }
    res = client.post("/api/albums", json=payload)
    assert res.status_code == 200
    album_id = res.json()["id"]

    # Verify album shows up in albums API
    albums_res = client.get("/api/albums")
    albums = albums_res.json()["albums"]
    assert any(a["id"] == album_id for a in albums)

    # Delete album
    del_res = client.delete(f"/api/albums/{album_id}")
    assert del_res.status_code == 200

    # Verify deleted
    albums_res2 = client.get("/api/albums")
    assert not any(a["id"] == album_id for a in albums_res2.json()["albums"])


def test_wishlist_kept_and_auto_removed_on_purchase(client):
    """Wishlist CRUD works and adding the album removes it from to_buy."""
    _auth(client)

    add_wish = client.post(
        "/api/to-buy",
        json={"artist": "Miles Davis", "album_title": "Kind of Blue", "album_year": "1959"},
    )
    assert add_wish.status_code == 200
    assert add_wish.json()["success"] is True

    # Duplicate wishlist entry rejected cleanly
    dup_wish = client.post(
        "/api/to-buy",
        json={"artist": "Miles Davis", "album_title": "Kind of Blue"},
    )
    assert dup_wish.status_code == 200
    assert dup_wish.json()["success"] is False

    # Public read returns item
    assert client.get("/api/to-buy").json()["count"] == 1

    # Adding the album to collection auto-removes it from wishlist
    add_album = client.post(
        "/api/albums",
        json={"artist": "Miles Davis", "album_title": "Kind of Blue", "album_year": "1959"},
    )
    assert add_album.status_code == 200
    assert client.get("/api/to-buy").json()["count"] == 0

    # Add another wishlist item and delete explicitly
    wish2 = client.post("/api/to-buy", json={"artist": "Radiohead", "album_title": "In Rainbows"})
    item_id = wish2.json()["id"]
    assert client.delete(f"/api/to-buy/{item_id}").status_code == 200
    assert client.get("/api/to-buy").json()["count"] == 0


def test_duplicate_prevention_and_deduplicate(client):
    """Adding an album twice without force returns 409, and deduplicate cleans existing duplicates."""
    _auth(client)

    payload = {
        "artist": "Daft Punk",
        "album_title": "Random Access Memories",
    }

    res1 = client.post("/api/albums", json=payload)
    assert res1.status_code == 200

    res2 = client.post("/api/albums", json=payload)
    assert res2.status_code == 409
    assert res2.json()["is_duplicate"] is True

    payload_force = {**payload, "force": True}
    res3 = client.post("/api/albums", json=payload_force)
    assert res3.status_code == 200

    dedupe_res = client.post("/api/deduplicate")
    assert dedupe_res.status_code == 200
    assert dedupe_res.json()["count"] >= 1
