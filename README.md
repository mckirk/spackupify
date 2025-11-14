# Spackupify

Backup and restore your Spotify playlists to and from a JSON file. Uses Spotipy for the Spotify Web API and Pydantic for a clean, typed backup format.

> Note: Spotify playlist folders are not available via the Web API and cannot be backed up or recreated. Algorithmic/editorial playlists (e.g., Discover Weekly) may be restricted by Spotify and not fully accessible.

## Features

- Backup: Export your playlists to a single JSON file
- Owned vs followed: Backup only your playlists by default; optionally include followed playlists with `--include-followed`
- Restore: Recreate playlists from a backup JSON (flat list, no folders)
- Robust parsing: Pydantic models for API responses and backup format

## Requirements

- Python 3.11+
- Spotify Developer credentials and OAuth setup:
	- `SPOTIPY_CLIENT_ID`
	- `SPOTIPY_CLIENT_SECRET`
	- `SPOTIPY_REDIRECT_URI` (must match your Spotify app settings)
- Packages: `spotipy`, `python-dotenv`, `pydantic>=2`

You can store credentials in a `.env` file in the project directory:

```env
SPOTIPY_CLIENT_ID=your_client_id
SPOTIPY_CLIENT_SECRET=your_client_secret
SPOTIPY_REDIRECT_URI=http://localhost:8888/callback
```

Scopes requested by the tool:

```
playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public
```

## Install

You can use either pip (virtualenv) or uv. Pick one approach.

### Option A: pip + venv

```bash
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install spotipy python-dotenv "pydantic>=2"
```

### Option B: uv (reads `pyproject.toml` and `uv.lock`)

```bash
uv venv
uv sync
```

## Usage

Run via Python directly from the repository root (no package install required):

```bash
# Backup only playlists you own
python main.py backup my_playlists.json

# Backup including followed playlists
python main.py backup my_playlists.json --include-followed

# Dry-run restore (prints what would be created)
python main.py restore my_playlists.json --dry-run

# Restore for real with a custom name prefix
python main.py restore my_playlists.json --name-prefix "RESTORED - "
```

If you used uv:

```bash
uv run python main.py backup my_playlists.json
```

### Backup behavior

- Exports each playlist’s metadata and items to a single JSON file
- By default includes only playlists you own; add `--include-followed` to include followed playlists

### Restore behavior

- Creates new playlists in your account (flat list; no folders)
- Adds only non-local tracks (Spotify API cannot add local files)
- Use `--dry-run` to preview what would be created without changing anything

## JSON Format

The backup file is a simple, versioned JSON. High-level shape:

```json
{
	"format_version": 1,
	"exported_at": "2025-01-01T00:00:00Z",
	"user_id": "your_spotify_user_id",
	"include_followed": false,
	"playlists": [
		{
			"name": "My Playlist",
			"description": "...",
			"public": true,
			"collaborative": false,
			"owner_id": "user123",
			"original_id": "37i9dQZF...",
			"original_uri": "spotify:playlist:...",
			"snapshot_id": "...",
			"tracks": [
				{
					"uri": "spotify:track:...",
					"name": "Song Title",
					"artists": ["Artist A", "Artist B"],
					"album": "Album Name",
					"added_at": "2025-01-01T00:00:00Z",
					"added_by": "user123",
					"is_local": false
				}
			]
		}
	]
}
```

Field validation and parsing is handled by Pydantic in `main.py`.

## Limitations

- Playlist folders are not exposed by the Spotify Web API and therefore cannot be backed up or restored
- Algorithmic/Spotify editorial playlists may be inaccessible or incomplete due to API restrictions
- Local tracks cannot be added via the Web API; they are skipped during restore

## Troubleshooting

- OAuth loop or stale token: delete the `.cache` file in the project directory and re-run
- Invalid redirect URI: ensure `SPOTIPY_REDIRECT_URI` matches exactly in both your environment and the Spotify Developer Dashboard
- Insufficient permissions: verify the scopes listed above are allowed for your app/account
- Rate limits: large restores add items in batches with small delays; re-run if you hit transient failures

## Development

- Python: 3.11+
- Entry point: `main.py` exposes a CLI with `backup` and `restore` subcommands
- Dependencies are declared in `pyproject.toml`

Suggested workflow:

```bash
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install spotipy python-dotenv "pydantic>=2"
python main.py --help
```

---

