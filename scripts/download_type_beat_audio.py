#!/usr/bin/env python3
"""Download official-audio versions of the top tracks in ``type_beats``.

Only download media that you own or are licensed/otherwise permitted to save.
This script deliberately does not try to bypass YouTube access controls.

Each ``artist.json`` provides the artist and their already ranked ``top_songs``.
For every song, the script searches YouTube, selects only a high-confidence
official-audio candidate, and converts its best audio stream to MP3 with
yt-dlp/FFmpeg.  Suspected music videos, live performances, and visualizers are
rejected before download.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError
except ImportError:  # pragma: no cover - gives a useful CLI error
    yt_dlp = None  # type: ignore[assignment]
    DownloadError = Exception


LOG = logging.getLogger("type_beat_audio")
VIDEO_MARKERS = re.compile(
    r"\b(official\s+(music\s+)?video|music\s+video|official\s+mv|\[?mv\]?|"
    r"lyric\s+video|lyrics?\s+video|visuali[sz]er|live|performance|concert|short\s+film|trailer|interview|"
    r"behind\s+the\s+scenes|reaction|dance\s+video)\b",
    re.IGNORECASE,
)
AUDIO_MARKERS = re.compile(
    r"\b(official\s+audio|audio\s+only|provided\s+to\s+youtube)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Track:
    artist: str
    title: str
    artist_dir: Path


class RunPaused(RuntimeError):
    """A service-wide failure means retrying the remaining catalog is harmful."""


def render_progress(
    completed: int, total: int, summary: dict[str, int], track: Track | None = None
) -> None:
    """Show one compact, dependency-free progress bar on interactive terminals."""
    width = 28
    ratio = completed / total if total else 1
    filled = round(width * ratio)
    label = ""
    if track:
        label = f" — {track.artist}: {track.title}"
    label = label[:76]
    message = (
        f"[{('=' * filled).ljust(width, '-')}] {completed}/{total} ({ratio:.0%}) "
        f"downloaded:{summary['downloaded']} skipped:{summary['skipped']} failed:{summary['failed']}{label}"
    )
    end = "\r" if sys.stderr.isatty() else "\n"
    print(message.ljust(160), end=end, file=sys.stderr, flush=True)


def normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def track_is_already_downloaded(track: Track) -> bool:
    """Avoid another YouTube search when an existing MP3 clearly matches a track."""
    requested = normalise(track.title)
    return any(requested in normalise(mp3.stem) for mp3 in track.artist_dir.glob("*.mp3"))


def iter_tracks(root: Path, artist_filter: set[str] | None) -> Iterable[Track]:
    """Yield at most the ranked ten tracks from every artist manifest."""
    for manifest in sorted(root.rglob("artist.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOG.warning("Skipping unreadable manifest %s: %s", manifest, exc)
            continue
        artist = data.get("artist")
        songs = data.get("top_songs")
        if not isinstance(artist, str) or not isinstance(songs, list):
            LOG.warning("Skipping malformed manifest %s", manifest)
            continue
        if artist_filter and normalise(artist) not in artist_filter:
            continue
        for song in songs[:10]:
            title = song.get("title") if isinstance(song, dict) else None
            if isinstance(title, str) and title.strip():
                yield Track(artist=artist, title=title.strip(), artist_dir=manifest.parent)


def candidate_score(candidate: dict[str, Any], track: Track) -> int | None:
    """Return a strict audio-confidence score, or None for a likely video."""
    title = str(candidate.get("title") or "")
    channel = str(candidate.get("channel") or candidate.get("uploader") or "")
    combined = f"{title} {channel}"
    if VIDEO_MARKERS.search(combined):
        return None

    title_words = set(normalise(title).split())
    wanted_words = set(normalise(track.title).split())
    # A search hit must substantially resemble the requested song title.
    if wanted_words and len(title_words & wanted_words) / len(wanted_words) < 0.55:
        return None

    score = 0
    if AUDIO_MARKERS.search(combined):
        score += 8
    if " - topic" in channel.casefold() or "topic" in channel.casefold():
        score += 7
    if normalise(track.artist) in normalise(combined):
        score += 3
    if normalise(track.title) in normalise(title):
        score += 3
    duration = candidate.get("duration")
    if isinstance(duration, (int, float)) and 30 <= duration <= 900:
        score += 1
    # Do not fall back to arbitrary user uploads: it must look like official audio.
    return score if score >= 7 else None


def search_options() -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "socket_timeout": 30,
        "retries": 3,
        "extractor_retries": 3,
    }


def find_audio_candidate(track: Track) -> dict[str, Any] | None:
    query = f"{track.artist} - {track.title} official audio"
    assert yt_dlp is not None
    with yt_dlp.YoutubeDL(search_options()) as extractor:
        results = extractor.extract_info(f"ytsearch10:{query}", download=False)
    entries = results.get("entries", []) if results else []
    ranked = [
        (score, entry)
        for entry in entries
        if isinstance(entry, dict)
        for score in [candidate_score(entry, track)]
        if score is not None and entry.get("id")
    ]
    return max(ranked, key=lambda item: item[0])[1] if ranked else None


def reject_video(info: dict[str, Any], *, incomplete: bool) -> str | None:
    """Last-line guard when yt-dlp expands the selected result's metadata."""
    del incomplete
    text = f"{info.get('title', '')} {info.get('channel', '')} {info.get('uploader', '')}"
    if VIDEO_MARKERS.search(text):
        return "rejected: selected upload is labelled as a music video or non-audio upload"
    return None


def download_options(destination: Path) -> dict[str, Any]:
    return {
        "format": "bestaudio/best",
        "noplaylist": True,
        "outtmpl": str(destination / "%(title).180B [%(id)s].%(ext)s"),
        "download_archive": str(destination / ".youtube-download-archive.txt"),
        "overwrites": False,
        "match_filter": reject_video,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "extractor_retries": 3,
        "sleep_interval": 1,
        "max_sleep_interval": 5,
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
            {"key": "FFmpegMetadata"},
        ],
        "addmetadata": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }


def is_age_restricted(exc: Exception) -> bool:
    """Age checks require an authenticated session and must not halt other tracks."""
    message = str(exc).casefold()
    return any(
        marker in message
        for marker in (
            "sign in to confirm your age",
            "age-restricted",
            "age restricted",
            "inappropriate for some users",
        )
    )


def is_rate_limited(exc: Exception) -> bool:
    message = str(exc).casefold()
    return not is_age_restricted(exc) and any(
        marker in message
        for marker in ("429", "rate limit", "too many requests", "sign in to confirm")
    )


def is_network_unavailable(exc: Exception) -> bool:
    message = str(exc).casefold()
    return any(marker in message for marker in ("failed to resolve", "name or service not known", "dns"))


def download_track(track: Track, attempts: int, dry_run: bool) -> str:
    if track_is_already_downloaded(track):
        return "already downloaded"
    for attempt in range(1, attempts + 1):
        try:
            candidate = find_audio_candidate(track)
            if candidate is None:
                return "no eligible official-audio search result"
            url = f"https://www.youtube.com/watch?v={candidate['id']}"
            if dry_run:
                return f"would download: {candidate.get('title', candidate['id'])}"
            assert yt_dlp is not None
            with yt_dlp.YoutubeDL(download_options(track.artist_dir)) as extractor:
                extractor.download([url])
            return "downloaded"
        except (DownloadError, TimeoutError, OSError) as exc:
            if is_network_unavailable(exc):
                raise RunPaused("Network/DNS is unavailable; preserve the remaining queue for a later resume.") from exc
            if is_age_restricted(exc):
                return "skipped: YouTube age verification required"
            if is_rate_limited(exc):
                raise RunPaused(
                    "YouTube is rate-limiting this IP; stop now and resume later or use an authorized "
                    "browser-cookie session."
                ) from exc
            if attempt == attempts:
                return f"failed after {attempts} attempts: {exc}"
            delay = min(60, (8 if is_rate_limited(exc) else 2) ** attempt) + random.random()
            LOG.warning("%s — retrying in %.1fs (%s)", track.title, delay, exc)
            time.sleep(delay)
    return "failed"  # unreachable, keeps type checkers satisfied


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1] / "type_beats"
    )
    parser.add_argument(
        "--artist", action="append", default=[], help="Artist name to process (repeatable)"
    )
    parser.add_argument(
        "--limit", type=int, help="Process at most this many tracks (useful for a small run)"
    )
    parser.add_argument(
        "--attempts", type=int, default=3, help="Search/download attempts per track (default: 3)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Search and report selections without downloading"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if yt_dlp is None:
        print("yt-dlp is required: python -m pip install yt-dlp", file=sys.stderr)
        return 2
    if not args.root.is_dir():
        print(f"type beats directory does not exist: {args.root}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    artist_filter = {normalise(name) for name in args.artist} or None
    tracks = list(iter_tracks(args.root, artist_filter))
    if args.limit is not None:
        tracks = tracks[: max(args.limit, 0)]
    if not tracks:
        LOG.error("No matching artist tracks found under %s", args.root)
        return 1
    summary: dict[str, int] = {"downloaded": 0, "skipped": 0, "failed": 0}
    render_progress(0, len(tracks), summary)
    try:
        for number, track in enumerate(tracks, start=1):
            result = download_track(track, max(args.attempts, 1), args.dry_run)
            status = (
                "downloaded"
                if result.startswith(("downloaded", "would download"))
                else "failed"
                if result.startswith("failed")
                else "skipped"
            )
            summary[status] += 1
            render_progress(number, len(tracks), summary, track)
            LOG.info("[%d/%d] %s — %s: %s", number, len(tracks), track.artist, track.title, result)
    except RunPaused as exc:
        LOG.error("Run paused: %s", exc)
        return 75
    if sys.stderr.isatty():
        print(file=sys.stderr)
    LOG.info("Complete: %(downloaded)d downloaded, %(skipped)d skipped, %(failed)d failed", summary)
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
