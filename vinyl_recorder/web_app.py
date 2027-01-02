"""
Web app to display and manage Katie's vinyl collection.
Includes public gallery and password-protected admin studio for MusicBrainz
album search, wishlist management, and collection administration.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import hmac
import json
import re
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from vinyl_recorder.config import Config, get_logger
from vinyl_recorder.database import AlbumRepository
from vinyl_recorder.musicbrainz import CoverArtFetcher

logger = get_logger()

MBID_RE = re.compile(r"^[A-Za-z0-9-]+$")


# ==== PYDANTIC REQUEST SCHEMAS ==== #

class LoginRequest(BaseModel):
    password: str


class AddAlbumRequest(BaseModel):
    artist: str
    album_title: str
    album_year: Optional[str] = ""
    cover_image_url: Optional[str] = ""
    tracklist: Optional[List[str]] = []
    confidence: Optional[str] = "high"
    force: Optional[bool] = False


class ToBuyRequest(BaseModel):
    artist: str
    album_title: str
    album_year: Optional[str] = None
    notes: Optional[str] = None


# ==== AUTH HELPERS ==== #

def get_admin_token() -> str:
    """Generate deterministic session token for valid admin password."""
    return hmac.new(
        Config.SECRET_KEY.encode(),
        Config.ADMIN_PASSWORD.encode(),
        hashlib.sha256,
    ).hexdigest()


def is_admin(request: Request) -> bool:
    """Check if request has valid admin cookie or Bearer token."""
    cookie_token = request.cookies.get("admin_session")
    expected = get_admin_token()
    if cookie_token and hmac.compare_digest(cookie_token, expected):
        return True

    auth = request.headers.get("Authorization")
    if auth and auth.startswith("Bearer "):
        token = auth[7:].strip()
        if hmac.compare_digest(token, Config.ADMIN_PASSWORD) or hmac.compare_digest(token, expected):
            return True

    return False


def require_admin(request: Request):
    """Raise 401 if request is not authenticated as admin."""
    if not is_admin(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required",
        )


def parse_tracklist(album: dict) -> list:
    """Parse tracklist JSON string into a list, returning [] on failure."""
    raw = album.get("tracklist")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return []


# ==== APP LIFECYCLE ==== #

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize repository and MusicBrainz client."""
    app.state.repo = AlbumRepository()
    app.state.cover_fetcher = CoverArtFetcher()

    yield

    app.state.repo.close()


app = FastAPI(title="Katie's Vinyl Collection", lifespan=lifespan)
templates = Jinja2Templates(directory="vinyl_recorder/templates")


# ==== PUBLIC ROUTES ==== #

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """Public page showing the entire collection."""
    repo = request.app.state.repo
    albums = repo.get_all_albums()

    for album in albums:
        album["tracklist"] = parse_tracklist(album)
        album["image_url"] = album.get("cover_image_url", "")

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "albums": albums,
            "total_count": len(albums),
            "is_admin": is_admin(request),
        },
    )


@app.get("/api/albums")
async def get_albums(request: Request):
    """API endpoint to get albums as JSON (public)."""
    repo = request.app.state.repo
    albums = repo.get_all_albums()

    for album in albums:
        album["tracklist"] = parse_tracklist(album)

    return {"albums": albums, "count": len(albums)}


@app.get("/api/to-buy")
async def get_to_buy(request: Request):
    """API endpoint to get the wishlist (public read)."""
    repo = request.app.state.repo
    items = repo.get_to_buy_list()
    return {"items": items, "count": len(items)}


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


# ==== AUTHENTICATION ROUTES ==== #

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Login page for admin studio."""
    if is_admin(request):
        return RedirectResponse(url="/admin", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(request=request, name="login.html", context={})


@app.post("/api/login")
async def login(payload: LoginRequest, response: Response):
    """Verify password and set 30-day session cookie."""
    if not hmac.compare_digest(payload.password, Config.ADMIN_PASSWORD):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect password",
        )

    res = JSONResponse({"success": True, "message": "Logged in successfully"})
    res.set_cookie(
        key="admin_session",
        value=get_admin_token(),
        max_age=60 * 60 * 24 * 30,  # 30 days
        httponly=True,
        samesite="lax",
        secure=Config.APP_ENV == "prod",
    )
    return res


@app.post("/api/logout")
async def logout(response: Response):
    """Log out and clear session cookie."""
    res = JSONResponse({"success": True, "message": "Logged out"})
    res.delete_cookie(key="admin_session")
    return res


# ==== PROTECTED ADMIN ROUTES ==== #

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    """Admin studio for MusicBrainz album search and wishlist management."""
    if not is_admin(request):
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    repo = request.app.state.repo
    albums = repo.get_all_albums()
    to_buy = repo.get_to_buy_list()

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "total_albums": len(albums),
            "total_to_buy": len(to_buy),
        },
    )


@app.get("/api/musicbrainz/search")
async def search_musicbrainz(
    request: Request,
    artist: str = "",
    album: str = "",
):
    """
    Search MusicBrainz release-groups by artist and/or album title (Admin Only).
    Returns deduplicated album cards annotated with `is_duplicate`.
    """
    require_admin(request)

    artist = artist.strip()
    album = album.strip()
    if not artist and not album:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter an artist name or album title to search.",
        )

    cover_fetcher = request.app.state.cover_fetcher
    repo = request.app.state.repo

    try:
        matches = await asyncio.to_thread(
            cover_fetcher.search_release_groups, artist=artist, album=album
        )
    except Exception as e:
        logger.error(f"MusicBrainz search failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach MusicBrainz. Please try again.",
        )

    results = [
        {
            **item,
            "is_duplicate": repo.is_duplicate(item["artist"], item["album_title"]),
        }
        for item in matches
    ]
    return {"success": True, "results": results}


@app.get("/api/musicbrainz/release-group/{release_group_id}")
async def get_musicbrainz_release_details(release_group_id: str, request: Request):
    """
    Fetch the tracklist (?inc=recordings) and verified front-500 cover art
    for a selected MusicBrainz release-group (Admin Only).
    """
    require_admin(request)

    rg_id = release_group_id.strip()
    if not rg_id or not MBID_RE.match(rg_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid release-group ID.",
        )

    cover_fetcher = request.app.state.cover_fetcher
    repo = request.app.state.repo

    try:
        details = await asyncio.to_thread(cover_fetcher.fetch_release_details, rg_id)
    except Exception as e:
        logger.error(f"MusicBrainz release lookup failed for {rg_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch tracklist from MusicBrainz. You can still enter it manually.",
        )

    is_duplicate = repo.is_duplicate(details["artist"], details["album_title"])
    return {"success": True, **details, "is_duplicate": is_duplicate}


@app.post("/api/albums")
async def add_album(payload: AddAlbumRequest, request: Request):
    """Add a confirmed album to the collection database (Admin Only)."""
    require_admin(request)
    repo = request.app.state.repo

    artist = payload.artist.strip()
    album_title = payload.album_title.strip()

    # Prevent accidental duplicates unless user explicitly checked force
    if not payload.force and repo.is_duplicate(artist, album_title):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "success": False,
                "is_duplicate": True,
                "message": f"'{artist} - {album_title}' is already in your collection.",
            },
        )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    image_name = f"web_{timestamp}.jpg"

    album_data = {
        "image_name": image_name,
        "process_date": datetime.now().isoformat(timespec="seconds"),
        "source": "web",
        "success": 1,
        "artist": artist,
        "album_title": album_title,
        "album_year": payload.album_year.strip() if payload.album_year else "",
        "confidence": payload.confidence or "high",
        "cover_image_url": payload.cover_image_url or "",
        "tracklist": json.dumps(payload.tracklist) if payload.tracklist else "",
    }

    album_id = repo.add_album(album_data)

    # If album was on the to_buy list, remove it
    try:
        to_buy_items = repo.get_to_buy_list()
        for item in to_buy_items:
            if (
                item["artist"].lower() == artist.lower()
                and item["album_title"].lower() == album_title.lower()
            ):
                repo.remove_from_to_buy(item["id"])
    except Exception as e:
        logger.warning(f"Failed to check to_buy list cleanup: {e}")

    return {"success": True, "id": album_id, "message": "Album added to collection"}


@app.post("/api/deduplicate")
async def deduplicate(request: Request):
    """Find and remove redundant duplicate albums from the database (Admin Only)."""
    require_admin(request)
    repo = request.app.state.repo
    removed = repo.deduplicate_collection()
    return {
        "success": True,
        "count": len(removed),
        "removed": removed,
        "message": f"Removed {len(removed)} duplicate album(s).",
    }


@app.delete("/api/albums/{album_id}")
async def delete_album(album_id: int, request: Request):
    """Delete an album from the collection (Admin Only)."""
    require_admin(request)
    repo = request.app.state.repo
    repo.delete_album(album_id)
    return {"success": True, "message": f"Album {album_id} deleted"}


@app.post("/api/to-buy")
async def add_to_buy_item(payload: ToBuyRequest, request: Request):
    """Add an item to the wishlist (Admin Only)."""
    require_admin(request)
    repo = request.app.state.repo

    if repo.is_on_buy_list(payload.artist, payload.album_title):
        return {"success": False, "message": "Already on your wishlist"}

    item_id = repo.add_to_buy(
        artist=payload.artist.strip(),
        album_title=payload.album_title.strip(),
        album_year=payload.album_year,
        notes=payload.notes,
    )
    return {"success": True, "id": item_id}


@app.delete("/api/to-buy/{item_id}")
async def remove_to_buy_item(item_id: int, request: Request):
    """Remove an item from the wishlist (Admin Only)."""
    require_admin(request)
    repo = request.app.state.repo
    repo.remove_from_to_buy(item_id)
    return {"success": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
