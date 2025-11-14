#!/usr/bin/env python3
"""
Backup and restore your Spotify playlists to/from a JSON file.

Important limitations from the Spotify Web API:
- Playlist *folders* are NOT exposed and cannot be created via the API.
- Algorithmic / Spotify-owned editorial playlists (e.g. Discover Weekly)
  may not be accessible for some apps due to API restrictions.

Features:
- Backup:
    - By default, backs up ONLY playlists you own.
    - Optionally, can include playlists you follow (not owned by you)
      via --include-followed.
- Restore:
    - Creates new playlists from a JSON backup (flat, no folder structure).
- Uses Pydantic:
    - For the backup format.
    - For parsing Spotify API responses (playlists and playlist items).

Requirements:

  - .env file or environment variables set:
      SPOTIPY_CLIENT_ID
      SPOTIPY_CLIENT_SECRET
      SPOTIPY_REDIRECT_URI
  - `pip install spotipy python-dotenv "pydantic>=2"`
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from typing import Iterable, List, Any

import spotipy
from spotipy.oauth2 import SpotifyOAuth
from spotipy.exceptions import SpotifyException

from dotenv import load_dotenv

from pydantic import BaseModel, Field, ConfigDict

# Load .env file (if present) into environment variables
load_dotenv()

# Scopes required for reading + creating/modifying playlists
SCOPES = " ".join(
    [
        "playlist-read-private",
        "playlist-read-collaborative",
        "playlist-modify-private",
        "playlist-modify-public",
    ]
)


# ---------------------------------------------------------------------------
# Pydantic base model
# ---------------------------------------------------------------------------


class FlexibleModel(BaseModel):
    """Base model that ignores unknown / extra fields from Spotify responses, etc."""

    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Pydantic models: Spotify API responses
# ---------------------------------------------------------------------------


class SpotifyUser(FlexibleModel):
    id: str


class SpotifyPlaylist(FlexibleModel):
    id: str
    name: str
    description: str
    public: bool
    collaborative: bool
    owner: SpotifyUser
    uri: str
    snapshot_id: str


class SpotifyPlaylistsPage(FlexibleModel):
    items: List[SpotifyPlaylist] = Field(default_factory=list)
    next: str | None


class SpotifyArtist(FlexibleModel):
    name: str | None


class SpotifyAlbum(FlexibleModel):
    name: str


class SpotifyTrack(FlexibleModel):
    uri: str
    name: str
    artists: List[SpotifyArtist] = Field(default_factory=list)
    album: SpotifyAlbum


class SpotifyPlaylistTrackAddedBy(FlexibleModel):
    id: str


class SpotifyPlaylistTrackItem(FlexibleModel):
    added_at: str
    added_by: SpotifyPlaylistTrackAddedBy
    is_local: bool
    track: SpotifyTrack


class SpotifyPlaylistItemsPage(FlexibleModel):
    items: List[SpotifyPlaylistTrackItem] = Field(default_factory=list)
    next: str | None


# ---------------------------------------------------------------------------
# Pydantic models: backup structure
# ---------------------------------------------------------------------------


class TrackItem(FlexibleModel):
    uri: str
    name: str
    artists: List[str] = Field(default_factory=list)
    album: str
    added_at: str
    added_by: str
    is_local: bool


class PlaylistBackup(FlexibleModel):
    name: str
    description: str
    public: bool
    collaborative: bool
    owner_id: str
    original_id: str
    original_uri: str
    snapshot_id: str

    tracks: List[TrackItem] = Field(default_factory=list)


class BackupFile(FlexibleModel):
    format_version: int = 1
    exported_at: str
    user_id: str
    include_followed: bool = False
    playlists: List[PlaylistBackup] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def chunked(seq: Iterable[Any], size: int) -> Iterable[List[Any]]:
    """Yield lists of length <= size from seq."""
    buf: List[Any] = []
    for item in seq:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def get_spotify_client() -> spotipy.Spotify:
    """Authenticate via OAuth and return a Spotipy client."""
    auth_manager = SpotifyOAuth(scope=SCOPES)
    return spotipy.Spotify(auth_manager=auth_manager)


# ---------------------------------------------------------------------------
# Spotify fetch functions (using Pydantic parsing)
# ---------------------------------------------------------------------------


def fetch_all_playlists(
    sp: spotipy.Spotify,
    user_id: str,
    include_followed: bool,
) -> List[SpotifyPlaylist]:
    """
    Fetch playlists visible to the current user, as Pydantic models.

    - If include_followed is False:
        Only playlists where owner.id == user_id are returned.
    - If include_followed is True:
        All playlists from current_user_playlists() are returned.
    """
    playlists: List[SpotifyPlaylist] = []

    results_raw = sp.current_user_playlists(limit=50)
    while True:
        page = SpotifyPlaylistsPage.model_validate(results_raw)

        for pl in page.items:
            if not include_followed and pl.owner.id != user_id:
                continue
            playlists.append(pl)

        if page.next:
            # spotipy expects the raw response dict for pagination
            results_raw = sp.next(results_raw)
        else:
            break

    return playlists


def fetch_playlist_tracks(sp: spotipy.Spotify, playlist_id: str) -> List[TrackItem]:
    """
    Fetch all items in a playlist as a list of TrackItem models,
    using Pydantic to parse the Spotify API responses.
    """
    items: List[TrackItem] = []

    try:
        results_raw = sp.playlist_items(
            playlist_id,
            limit=100,
            offset=0,
            additional_types=("track",),
        )
    except SpotifyException as e:
        log(f"Failed to fetch items for playlist {playlist_id}: {e}")
        return items

    while True:
        page = SpotifyPlaylistItemsPage.model_validate(results_raw)

        for entry in page.items:
            track = entry.track
            if not track or not track.uri:
                continue

            item = TrackItem(
                uri=track.uri,
                name=track.name,
                artists=[a.name for a in track.artists if a.name],
                album=track.album.name,
                added_at=entry.added_at,
                added_by=entry.added_by.id,
                is_local=entry.is_local,
            )
            items.append(item)

        if page.next:
            results_raw = sp.next(results_raw)
        else:
            break

    return items


# ---------------------------------------------------------------------------
# Backup / restore using Pydantic models
# ---------------------------------------------------------------------------


def backup_playlists(
    sp: spotipy.Spotify,
    output_path: str,
    include_followed: bool = False,
) -> None:
    """Export playlists and their tracks to JSON using Pydantic models."""
    me = sp.current_user()

    assert me and "id" in me, "Failed to fetch current user info"

    user_id = me["id"]
    log(f"Backing up playlists for user: {user_id}")
    log(f"Include followed playlists: {include_followed}")

    playlists_api = fetch_all_playlists(
        sp=sp,
        user_id=user_id,
        include_followed=include_followed,
    )
    log(f"Found {len(playlists_api)} playlists to back up")

    playlists_export: List[PlaylistBackup] = []

    for idx, pl in enumerate(playlists_api, start=1):
        playlist_id = pl.id
        name = pl.name
        owner_id = pl.owner.id

        log(
            f"[{idx}/{len(playlists_api)}] Fetching tracks for playlist: "
            f"{name!r} ({playlist_id}), owner={owner_id}"
        )

        tracks = fetch_playlist_tracks(sp, playlist_id)

        playlist_obj = PlaylistBackup(
            name=name,
            description=pl.description,
            public=pl.public,
            collaborative=pl.collaborative,
            owner_id=owner_id,
            original_id=playlist_id,
            original_uri=pl.uri,
            snapshot_id=pl.snapshot_id,
            tracks=tracks,
        )

        playlists_export.append(playlist_obj)

    backup = BackupFile(
        format_version=1,
        exported_at=datetime.now(timezone.utc).isoformat(),
        user_id=user_id,
        include_followed=include_followed,
        playlists=playlists_export,
    )

    # Serialize via Pydantic
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(backup.model_dump(mode="python"), f, ensure_ascii=False, indent=2)

    log(f"Backup written to {output_path}")


def restore_playlists(
    sp: spotipy.Spotify,
    backup_path: str,
    name_prefix: str = "RESTORED - ",
    dry_run: bool = False,
) -> None:
    """Create new playlists from a backup JSON file using Pydantic models."""
    with open(backup_path, "r", encoding="utf-8") as f:
        raw = f.read()

    # Parse and validate via Pydantic
    backup = BackupFile.model_validate_json(raw)

    playlists = backup.playlists
    me = sp.current_user()

    assert me and "id" in me, "Failed to fetch current user info"

    user_id = me["id"]

    log(f"Restoring {len(playlists)} playlists into account: {user_id}")
    log(f"Dry run: {dry_run}")

    for idx, pl in enumerate(playlists, start=1):
        original_name = pl.name or "Unnamed playlist"
        new_name = f"{name_prefix}{original_name}"

        # Local tracks cannot be added via Web API
        uris = [t.uri for t in pl.tracks if t.uri and not t.is_local]

        log(
            f"[{idx}/{len(playlists)}] "
            f"Would create playlist {new_name!r} with {len(uris)} non-local tracks"
        )

        if dry_run:
            continue

        # Create the playlist
        try:
            created = sp.user_playlist_create(
                user=user_id,
                name=new_name,
                public=pl.public,
                collaborative=pl.collaborative,
                description=pl.description,
            )
        except SpotifyException as e:
            log(f"Failed to create playlist {new_name!r}: {e}")
            continue

        assert created and "id" in created, "Failed to create playlist"

        new_playlist_id = created["id"]

        # Add tracks in chunks of 100 (API limit)
        for chunk in chunked(uris, 100):
            try:
                sp.playlist_add_items(new_playlist_id, chunk)
            except SpotifyException as e:
                log(f"Failed to add some items to {new_name!r}: {e}")
                break
            # Small delay to be gentle with rate limits
            time.sleep(0.1)

        log(f"Created playlist {new_name!r} ({new_playlist_id})")

    log("Restore operation completed.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Backup and restore Spotify playlists to/from JSON (no folder structure). "
            "By default, only your own playlists are backed up."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Backup subcommand
    backup_parser = subparsers.add_parser("backup", help="Export playlists to JSON.")
    backup_parser.add_argument("output", help="Output JSON file path.")
    backup_parser.add_argument(
        "--include-followed",
        action="store_true",
        help=(
            "Include playlists you follow (not owned by you) in the backup. "
            "Disabled by default."
        ),
    )

    # Restore subcommand
    restore_parser = subparsers.add_parser(
        "restore", help="Restore playlists from JSON backup."
    )
    restore_parser.add_argument("input", help="Input JSON backup file path.")
    restore_parser.add_argument(
        "--name-prefix",
        default="RESTORED - ",
        help="Prefix to add to restored playlist names (default: 'RESTORED - ').",
    )
    restore_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not create playlists; just print what would be done.",
    )

    args = parser.parse_args()

    sp = get_spotify_client()

    if args.command == "backup":
        backup_playlists(
            sp,
            args.output,
            include_followed=getattr(args, "include_followed", False),
        )
    elif args.command == "restore":
        restore_playlists(
            sp,
            args.input,
            name_prefix=getattr(args, "name_prefix", "RESTORED - "),
            dry_run=getattr(args, "dry_run", False),
        )
    else:
        parser.error("Unknown command")


if __name__ == "__main__":
    main()
