"""Tests for CoverArtFetcher and MusicBrainz search/tracklist lookup."""

from unittest.mock import MagicMock, patch

import pytest
import requests as req_mod

from vinyl_recorder.musicbrainz import (
    CoverArtFetcher,
    _extract_tracklist,
    _format_artist_credit,
)


class TestHelpers:
    def test_format_artist_credit_with_joinphrase(self):
        credits = [
            {"name": "Simon", "joinphrase": " & "},
            {"name": "Garfunkel", "joinphrase": ""},
        ]
        assert _format_artist_credit(credits) == "Simon & Garfunkel"

    def test_extract_tracklist_vinyl_sides(self):
        media = [
            {
                "position": 1,
                "tracks": [
                    {"number": "A1", "title": "Second Hand News"},
                    {"number": "A2", "title": "Dreams"},
                ],
            },
            {
                "position": 2,
                "tracks": [
                    {"number": "B1", "title": "The Chain"},
                ],
            },
        ]
        assert _extract_tracklist(media) == [
            "A1 Second Hand News",
            "A2 Dreams",
            "B1 The Chain",
        ]

    def test_extract_tracklist_multi_disc_numeric(self):
        media = [
            {
                "position": 1,
                "tracks": [{"number": "1", "title": "Intro"}],
            },
            {
                "position": 2,
                "tracks": [{"number": "1", "recording": {"title": "Outro"}}],
            },
        ]
        assert _extract_tracklist(media) == ["1-1 Intro", "2-1 Outro"]


class TestSearchRelease:
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_mbid_when_found(self, mock_get):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "releases": [{"id": "abc-123"}, {"id": "def-456"}]
        }
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        mbid = fetcher._search_release("Nirvana", "Nevermind")

        assert mbid == "abc-123"

    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_none_when_no_releases(self, mock_get):
        mock_response = MagicMock()
        mock_response.json.return_value = {"releases": []}
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        assert fetcher._search_release("Unknown", "Unknown") is None

    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_none_on_request_error(self, mock_get):
        mock_get.side_effect = req_mod.RequestException("boom")

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        assert fetcher._search_release("Nirvana", "Nevermind") is None


class TestFetchCoverUrl:
    @patch("vinyl_recorder.musicbrainz.requests.head")
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_front_500_cover_url_on_success(self, mock_get, mock_head):
        mock_search = MagicMock()
        mock_search.json.return_value = {"releases": [{"id": "abc-123"}]}
        mock_search.raise_for_status.return_value = None
        mock_get.return_value = mock_search

        mock_head_resp = MagicMock()
        mock_head_resp.status_code = 200
        mock_head_resp.url = "https://coverartarchive.org/release/abc-123/front-500.jpg"
        mock_head.return_value = mock_head_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        url = fetcher.fetch_cover_url("Nirvana", "Nevermind")
        assert url == "https://coverartarchive.org/release/abc-123/front-500.jpg"
        assert mock_head.call_args[0][0].endswith("/front-500")

    @patch("vinyl_recorder.musicbrainz.requests.head")
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_none_when_caa_404(self, mock_get, mock_head):
        mock_search = MagicMock()
        mock_search.json.return_value = {"releases": [{"id": "abc-123"}]}
        mock_search.raise_for_status.return_value = None
        mock_get.return_value = mock_search

        mock_head_resp = MagicMock()
        mock_head_resp.status_code = 404
        mock_head.return_value = mock_head_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        assert fetcher.fetch_cover_url("Nirvana", "Nevermind") is None

    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_none_when_no_mbid(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"releases": []}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        assert fetcher.fetch_cover_url("Unknown", "Unknown") is None


class TestSearchReleaseGroups:
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_returns_deduplicated_album_cards_with_front_500(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {
            "release-groups": [
                {
                    "id": "rg-1",
                    "title": "Rumours",
                    "first-release-date": "1977-02-04",
                    "primary-type": "Album",
                    "artist-credit": [{"name": "Fleetwood Mac", "joinphrase": ""}],
                }
            ]
        }
        mock_get.return_value = mock_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        results = fetcher.search_release_groups(artist="Fleetwood Mac", album="Rumours")

        assert results == [
            {
                "release_group_id": "rg-1",
                "artist": "Fleetwood Mac",
                "album_title": "Rumours",
                "album_year": "1977",
                "primary_type": "Album",
                "cover_url": "https://coverartarchive.org/release-group/rg-1/front-500",
            }
        ]
        sent_params = mock_get.call_args.kwargs["params"]
        assert 'releasegroup:"Rumours"' in sent_params["query"]
        assert 'artist:"Fleetwood Mac"' in sent_params["query"]

    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_artist_only_query(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {"release-groups": []}
        mock_get.return_value = mock_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        fetcher.search_release_groups(artist="Pink Floyd")

        sent_params = mock_get.call_args.kwargs["params"]
        assert sent_params["query"] == 'artist:"Pink Floyd"'

    def test_empty_query_returns_empty_list(self):
        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        assert fetcher.search_release_groups(artist="   ", album="") == []

    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_raises_on_network_error(self, mock_get):
        mock_get.side_effect = req_mod.RequestException("timeout")
        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        with pytest.raises(req_mod.RequestException):
            fetcher.search_release_groups(artist="Nirvana")


class TestFetchReleaseDetails:
    @patch("vinyl_recorder.musicbrainz.requests.head")
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_selects_earliest_official_release_and_fetches_recordings(
        self, mock_get, mock_head
    ):
        browse_resp = MagicMock()
        browse_resp.raise_for_status.return_value = None
        browse_resp.json.return_value = {
            "releases": [
                {
                    "id": "rel-reissue",
                    "status": "Official",
                    "date": "2011-01-01",
                    "cover-art-archive": {"front": True},
                },
                {
                    "id": "rel-bootleg",
                    "status": "Bootleg",
                    "date": "1976-01-01",
                    "cover-art-archive": {"front": False},
                },
                {
                    "id": "rel-original",
                    "status": "Official",
                    "date": "1977-02-04",
                    "cover-art-archive": {"front": True},
                },
            ]
        }

        lookup_resp = MagicMock()
        lookup_resp.raise_for_status.return_value = None
        lookup_resp.json.return_value = {
            "id": "rel-original",
            "title": "Rumours",
            "date": "1977-02-04",
            "artist-credit": [{"name": "Fleetwood Mac", "joinphrase": ""}],
            "media": [
                {
                    "position": 1,
                    "tracks": [
                        {"number": "1", "title": "Second Hand News"},
                        {"number": "2", "title": "Dreams"},
                    ],
                }
            ],
        }

        mock_get.side_effect = [browse_resp, lookup_resp]

        # Simulate release-group cover 404, falling back to release front-500
        head_rg = MagicMock(status_code=404)
        head_rel = MagicMock(
            status_code=200,
            url="https://coverartarchive.org/release/rel-original/front-500.jpg",
        )
        mock_head.side_effect = [head_rg, head_rel]

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        details = fetcher.fetch_release_details("rg-rumours")

        assert details["release_id"] == "rel-original"
        assert details["artist"] == "Fleetwood Mac"
        assert details["album_title"] == "Rumours"
        assert details["album_year"] == "1977"
        assert details["cover_image_url"] == (
            "https://coverartarchive.org/release/rel-original/front-500.jpg"
        )
        assert details["tracklist"] == ["1 Second Hand News", "2 Dreams"]

        lookup_call = mock_get.call_args_list[1]
        assert lookup_call[0][0].endswith("/release/rel-original")
        assert "recordings" in lookup_call.kwargs["params"]["inc"]

    @patch("vinyl_recorder.musicbrainz.requests.head")
    @patch("vinyl_recorder.musicbrainz.requests.get")
    def test_handles_no_releases_for_group(self, mock_get, mock_head):
        browse_resp = MagicMock()
        browse_resp.raise_for_status.return_value = None
        browse_resp.json.return_value = {"releases": []}
        mock_get.return_value = browse_resp

        head_resp = MagicMock(
            status_code=200,
            url="https://coverartarchive.org/release-group/rg-empty/front-500.jpg",
        )
        mock_head.return_value = head_resp

        fetcher = CoverArtFetcher(rate_limit_seconds=0)
        details = fetcher.fetch_release_details("rg-empty")

        assert details["release_id"] == ""
        assert details["tracklist"] == []
        assert details["cover_image_url"].endswith("/front-500.jpg")
