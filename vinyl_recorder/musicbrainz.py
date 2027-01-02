"""
MusicBrainz + Cover Art Archive client for searching albums, fetching
tracklists, and retrieving album cover art.

Uses the public MusicBrainz REST API (no key required, just a User-Agent)
and the Cover Art Archive (`front-500`).

Rate limit: MusicBrainz asks for no more than 1 request per second.
"""

import time
import requests
from typing import Optional, List, Tuple

from vinyl_recorder.config import get_logger

logger = get_logger()

USER_AGENT = "vinyl_recorder/1.0 ( https://github.com/peted900/vinyl-recorder )"
MB_SEARCH_URL = "https://musicbrainz.org/ws/2/release/"
MB_RELEASE_GROUP_URL = "https://musicbrainz.org/ws/2/release-group/"
CAA_FRONT_URL = "https://coverartarchive.org/release/{mbid}/front-500"
CAA_RG_FRONT_URL = "https://coverartarchive.org/release-group/{mbid}/front-500"


def _escape_lucene(value: str) -> str:
    """Escape double quotes and backslashes for MusicBrainz Lucene queries."""
    return value.replace("\\", "\\\\").replace('"', '\\"').strip()


def _format_artist_credit(artist_credit: list) -> str:
    """Join MusicBrainz artist-credit entries into a single display string."""
    parts = []
    for credit in artist_credit or []:
        if isinstance(credit, str):
            parts.append(credit)
        elif isinstance(credit, dict):
            name = credit.get("name") or credit.get("artist", {}).get("name", "")
            joinphrase = credit.get("joinphrase", "")
            parts.append(f"{name}{joinphrase}")
    return "".join(parts).strip()


def _extract_tracklist(media: list) -> List[str]:
    """Extract formatted tracklist strings from a MusicBrainz release's media list."""
    if not media:
        return []

    multi_disc = len(media) > 1
    tracks: List[str] = []

    for disc_idx, medium in enumerate(media, start=1):
        disc_pos = medium.get("position") or disc_idx
        for track in medium.get("tracks", []):
            title = (
                track.get("title")
                or track.get("recording", {}).get("title")
                or ""
            ).strip()
            if not title:
                continue

            number = str(track.get("number") or track.get("position") or "").strip()
            if multi_disc and number.isdigit():
                tracks.append(f"{disc_pos}-{number} {title}")
            elif number:
                tracks.append(f"{number} {title}")
            else:
                tracks.append(title)

    return tracks


def _release_sort_key(rel: dict) -> tuple:
    """Prefer Official releases, earliest release date, and releases with front art."""
    is_not_official = rel.get("status") != "Official"
    date = (rel.get("date") or "").strip()
    date_sort = date if date else "9999-99-99"
    has_front = rel.get("cover-art-archive", {}).get("front") is True
    return (is_not_official, not bool(date), date_sort, not has_front)


class CoverArtFetcher:
    def __init__(self, rate_limit_seconds: float = 1.0):
        self.rate_limit_seconds = rate_limit_seconds
        self._last_request_time = 0.0

    def _throttle(self):
        """Sleep just enough to respect MusicBrainz's 1 req/sec limit."""
        elapsed = time.time() - self._last_request_time
        wait = self.rate_limit_seconds - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request_time = time.time()

    def _search_release(self, artist: str, album: str) -> Optional[str]:
        """Search MusicBrainz for a release and return the first MBID (or None)."""
        releases, _ = self._search_candidates(artist, album)
        return releases[0] if releases else None

    def _search_candidates(self, artist: str, album: str) -> Tuple[List[str], List[str]]:
        """
        Search MusicBrainz and return:
        - List of release MBIDs (prioritizing releases flagged with front cover art)
        - List of release-group MBIDs
        """
        self._throttle()
        query = f'release:"{_escape_lucene(album)}" AND artist:"{_escape_lucene(artist)}"'
        try:
            response = requests.get(
                MB_SEARCH_URL,
                params={"query": query, "fmt": "json", "limit": 10},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            response.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"MusicBrainz search failed for {artist} - {album}: {e}")
            return [], []

        data = response.json()
        releases_data = data.get("releases", [])
        if not releases_data:
            logger.warning(f"No MusicBrainz release for: {artist} - {album}")
            return [], []

        releases_with_art = []
        other_releases = []
        rg_ids = []

        for rel in releases_data:
            rel_id = rel.get("id")
            if not rel_id:
                continue

            has_front = rel.get("cover-art-archive", {}).get("front") is True
            if has_front:
                releases_with_art.append(rel_id)
            else:
                other_releases.append(rel_id)

            rg_id = rel.get("release-group", {}).get("id")
            if rg_id and rg_id not in rg_ids:
                rg_ids.append(rg_id)

        ordered_releases = releases_with_art + other_releases
        return ordered_releases, rg_ids

    def _check_caa_url(self, url: str) -> Optional[str]:
        """Verify image exists on Cover Art Archive via HEAD request."""
        try:
            head = requests.head(
                url,
                headers={"User-Agent": USER_AGENT},
                allow_redirects=True,
                timeout=10,
            )
            if head.status_code == 200:
                return head.url
        except requests.RequestException:
            pass
        return None

    def fetch_cover_url(self, artist: str, album: str) -> Optional[str]:
        """
        Search MusicBrainz for an album and return a cover art URL from
        the Cover Art Archive. Checks both release and release-group endpoints.
        """
        releases, rg_ids = self._search_candidates(artist, album)
        if not releases and not rg_ids:
            return None

        # 1. Try releases (prioritized by those with artwork)
        for mbid in releases[:5]:
            url = CAA_FRONT_URL.format(mbid=mbid)
            found = self._check_caa_url(url)
            if found:
                return found

        # 2. Try release-groups (holds master cover art for albums)
        for rg_id in rg_ids[:3]:
            url = CAA_RG_FRONT_URL.format(mbid=rg_id)
            found = self._check_caa_url(url)
            if found:
                return found

        logger.warning(f"No cover art found on CAA for {artist} - {album}")
        return None

    def search_release_groups(
        self, artist: str, album: str = "", limit: int = 12
    ) -> List[dict]:
        """
        Search MusicBrainz release-groups by artist and/or album title so
        results are deduplicated albums instead of individual pressings.

        Returns direct Cover Art Archive front-500 URLs for fast rendering.
        """
        escaped_artist = _escape_lucene(artist) if artist else ""
        escaped_album = _escape_lucene(album) if album else ""

        clauses = []
        if escaped_album:
            clauses.append(f'releasegroup:"{escaped_album}"')
        if escaped_artist:
            clauses.append(f'artist:"{escaped_artist}"')

        if not clauses:
            return []

        query = " AND ".join(clauses)
        self._throttle()

        try:
            response = requests.get(
                MB_RELEASE_GROUP_URL,
                params={"query": query, "fmt": "json", "limit": limit},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            response.raise_for_status()
        except requests.RequestException as e:
            logger.error(
                f"MusicBrainz release-group search failed for {artist!r} - {album!r}: {e}"
            )
            raise

        data = response.json()
        results: List[dict] = []

        for rg in data.get("release-groups", []):
            rg_id = rg.get("id")
            if not rg_id:
                continue

            first_release_date = (rg.get("first-release-date") or "").strip()
            results.append(
                {
                    "release_group_id": rg_id,
                    "artist": _format_artist_credit(rg.get("artist-credit", [])),
                    "album_title": (rg.get("title") or "").strip(),
                    "album_year": first_release_date[:4] if first_release_date else "",
                    "primary_type": (rg.get("primary-type") or "").strip(),
                    "cover_url": CAA_RG_FRONT_URL.format(mbid=rg_id),
                }
            )

        return results

    def _browse_releases_for_group(self, release_group_id: str) -> List[dict]:
        """Fetch releases belonging to a release-group."""
        self._throttle()
        response = requests.get(
            MB_SEARCH_URL,
            params={
                "release-group": release_group_id,
                "fmt": "json",
                "limit": 25,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        response.raise_for_status()
        return response.json().get("releases", [])

    def _lookup_release_with_recordings(self, release_id: str) -> dict:
        """Fetch a single MusicBrainz release including recordings and artist credits."""
        self._throttle()
        response = requests.get(
            f"{MB_SEARCH_URL}{release_id}",
            params={"inc": "recordings+artist-credits", "fmt": "json"},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()

    def fetch_release_details(self, release_group_id: str) -> dict:
        """
        Look up a release-group's best release to retrieve its real tracklist
        (?inc=recordings) and verify higher-res front-500 cover art.
        """
        releases = self._browse_releases_for_group(release_group_id)
        if not releases:
            cover_url = self._check_caa_url(CAA_RG_FRONT_URL.format(mbid=release_group_id)) or ""
            return {
                "release_group_id": release_group_id,
                "release_id": "",
                "artist": "",
                "album_title": "",
                "album_year": "",
                "cover_image_url": cover_url,
                "tracklist": [],
            }

        ordered = sorted(releases, key=_release_sort_key)

        selected_detail: dict = {}
        selected_id = ""
        tracklist: List[str] = []

        for candidate in ordered[:3]:
            rel_id = candidate.get("id")
            if not rel_id:
                continue
            detail = self._lookup_release_with_recordings(rel_id)
            candidate_tracks = _extract_tracklist(detail.get("media", []))
            if not selected_id:
                selected_id = rel_id
                selected_detail = detail
                tracklist = candidate_tracks
            if candidate_tracks:
                selected_id = rel_id
                selected_detail = detail
                tracklist = candidate_tracks
                break

        # Earliest non-empty Official release date gives the canonical album year
        official_dated = sorted(
            (r.get("date") or "").strip()
            for r in ordered
            if r.get("status") == "Official" and (r.get("date") or "").strip()
        )
        all_dated = sorted(
            (r.get("date") or "").strip()
            for r in ordered
            if (r.get("date") or "").strip()
        )
        dated = official_dated or all_dated
        album_year = dated[0][:4] if dated else ""
        if not album_year and selected_detail.get("date"):
            album_year = selected_detail["date"][:4]

        # Resolve front-500 cover art: prefer release-group master art, then release fallbacks
        cover_url = self._check_caa_url(CAA_RG_FRONT_URL.format(mbid=release_group_id))
        if not cover_url and selected_id:
            cover_url = self._check_caa_url(CAA_FRONT_URL.format(mbid=selected_id))
        if not cover_url:
            art_candidates = [
                r["id"]
                for r in ordered
                if r.get("id")
                and r.get("id") != selected_id
                and r.get("cover-art-archive", {}).get("front") is True
            ]
            for rel_id in art_candidates[:2]:
                cover_url = self._check_caa_url(CAA_FRONT_URL.format(mbid=rel_id))
                if cover_url:
                    break

        return {
            "release_group_id": release_group_id,
            "release_id": selected_id,
            "artist": _format_artist_credit(selected_detail.get("artist-credit", [])),
            "album_title": (selected_detail.get("title") or "").strip(),
            "album_year": album_year,
            "cover_image_url": cover_url or "",
            "tracklist": tracklist,
        }
