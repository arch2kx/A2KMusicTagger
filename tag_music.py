#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import re
import shutil
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, TSRC, ID3NoHeaderError
from mutagen.flac import Picture
from mutagen.mp3 import MP3
from mutagen.ogg import OggPage
from mutagen.oggopus import OggOpus

DEFAULT_DIR = Path.home() / "Music/Music/ArchKunMusicPlaylist"
USER_AGENT = "hardbass-tagger/1.0 (https://github.com/arch2kx)"
MB = "https://musicbrainz.org/ws/2"
DEEZER = "https://api.deezer.com"
FIELDS = ["title", "artist", "album", "albumartist", "genre", "date", "track", "isrc"]
FRAMES = {"title": TIT2, "artist": TPE1, "album": TALB, "albumartist": TPE2,
          "genre": TCON, "date": TDRC, "track": TRCK, "isrc": TSRC}
SUFFIXES = (".mp3", ".opus")

last_mb_call = 0.0


def fetch(url, binary=False):
    global last_mb_call
    if url.startswith(MB):
        time.sleep(max(0.0, 1.1 - (time.time() - last_mb_call)))
        last_mb_call = time.time()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    if binary:
        return data
    result = json.loads(data)
    if isinstance(result, dict) and "error" in result:
        raise ValueError(f"API error: {result['error']}")
    return result


def query(base, **params):
    return fetch(f"{base}?{urllib.parse.urlencode(params)}")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\(\[]\s*(feat|ft)\b\.?[^\)\]]*[\)\]]", "", text)
    text = re.sub(r"\b(feat|ft)\b\.?.*$", "", text)
    return "".join(c for c in text if c.isalnum())


def parse_filename(path):
    artists, sep, title = path.stem.partition(" - ")
    if not sep:
        return [], path.stem
    return [a.strip() for a in re.split(r",|&", artists) if a.strip()], title.strip()


def matches(title, artists, found_title, found_artists, length, found_length):
    if normalize(title) != normalize(found_title):
        return False
    wanted = {normalize(a) for a in artists}
    if not wanted & {normalize(a) for a in found_artists}:
        return False
    return not found_length or abs(length - found_length) <= 4


def release_rank(release):
    group = release.get("release-group", {})
    return (
        release.get("status") != "Official",
        bool(group.get("secondary-types")),
        group.get("primary-type") not in ("Single", "Album", "EP"),
        release.get("date") or "9999",
    )


def from_musicbrainz(title, artists, length):
    clean = re.sub(r"\s*\(?\b(feat|ft)\b\.?.*$", "", title, flags=re.I).replace('"', "")
    first = artists[0].replace('"', "")
    found = query(f"{MB}/recording", query=f'recording:"{clean}" AND artist:"{first}"', fmt="json", limit=15)
    for rec in found.get("recordings", []):
        credit = rec.get("artist-credit", [])
        names = [c["name"] for c in credit]
        if not matches(title, artists, rec["title"], names, length, (rec.get("length") or 0) / 1000):
            continue
        releases = [r for r in rec.get("releases", []) if r.get("status") == "Official"]
        if not releases:
            continue
        release = min(releases, key=release_rank)
        full = query(f"{MB}/release/{release['id']}", fmt="json",
                     inc="recordings+artist-credits+isrcs+genres+release-groups")
        meta = {
            "title": rec["title"],
            "artist": "".join(c["name"] + c.get("joinphrase", "") for c in credit),
            "album": full.get("title"),
            "albumartist": "".join(c["name"] + c.get("joinphrase", "") for c in full.get("artist-credit", [])),
            "date": full.get("date"),
        }
        genres = full.get("genres") or full.get("release-group", {}).get("genres") or []
        if genres:
            meta["genre"] = max(genres, key=lambda g: g.get("count", 0))["name"]
        for medium in full.get("media", []):
            for track in medium.get("tracks", []):
                if track.get("recording", {}).get("id") == rec["id"]:
                    meta["track"] = f"{track['position']}/{medium['track-count']}"
                    isrcs = track["recording"].get("isrcs") or []
                    if len(isrcs) == 1:
                        meta["isrc"] = isrcs[0]
        if full.get("cover-art-archive", {}).get("front"):
            meta["artwork"] = f"https://coverartarchive.org/release/{release['id']}/front-1200"
        meta["source"] = f"https://musicbrainz.org/release/{release['id']}"
        return meta
    return None


def from_deezer(title, artists, length):
    found = query(f"{DEEZER}/search", q=f"{artists[0]} {title}", limit=15)
    for hit in found.get("data", []):
        if normalize(hit["title"]) != normalize(title):
            continue
        track = fetch(f"{DEEZER}/track/{hit['id']}")
        names = [c["name"] for c in track.get("contributors", [])] or [track["artist"]["name"]]
        if not matches(title, artists, track["title"], names, length, track.get("duration")):
            continue
        album = fetch(f"{DEEZER}/album/{track['album']['id']}")
        genres = album.get("genres", {}).get("data", [])
        position = track.get("track_position")
        return {
            "title": track["title"],
            "artist": ", ".join(names),
            "album": album.get("title"),
            "albumartist": album.get("artist", {}).get("name"),
            "genre": genres[0]["name"] if genres else None,
            "date": album.get("release_date"),
            "track": f"{position}/{album['nb_tracks']}" if position else None,
            "isrc": track.get("isrc"),
            "artwork": album.get("cover_xl"),
            "source": track.get("link"),
        }
    return None


def lookup(path, length):
    artists, title = parse_filename(path)
    if not artists:
        return {}, ["filename is not 'Artist - Title'"]
    results, errors = [], []
    for provider in (from_musicbrainz, from_deezer):
        try:
            results.append(provider(title, artists, length))
        except (OSError, ValueError, KeyError) as error:
            results.append(None)
            errors.append(f"{provider.__name__}: {error}")
    primary, secondary = results
    if not primary:
        return secondary or {}, errors
    meta = {k: v for k, v in primary.items() if v}
    if secondary:
        same_isrc = meta.get("isrc") and meta["isrc"] == secondary.get("isrc")
        same_album = normalize(meta.get("album", "")) == normalize(secondary.get("album") or "")
        if same_album:
            for key, value in secondary.items():
                if value and not meta.get(key):
                    meta[key] = value
        elif same_isrc and secondary.get("genre"):
            meta.setdefault("genre", secondary["genre"])
    return meta, errors


def load_artwork(location, base):
    if location.startswith(("http://", "https://")):
        data = fetch(location, binary=True)
    else:
        data = (base / Path(location).expanduser()).read_bytes()
    if data.startswith(b"\xff\xd8\xff"):
        return data, "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return data, "image/png"
    raise ValueError("artwork is not JPEG or PNG")


def mp3_audio(path):
    data = path.read_bytes()
    start, end = 0, len(data)
    while data[start:start + 3] == b"ID3":
        size = 0
        for byte in data[start + 6:start + 10]:
            size = (size << 7) | (byte & 0x7F)
        start += 10 + size + (10 if data[start + 5] & 0x10 else 0)
    if data[end - 128:end - 125] == b"TAG":
        end -= 128
    return data[start:end].lstrip(b"\0")


def opus_audio(path):
    # The first two packets are the header and the tags. Saving renumbers the
    # pages, so only the packets can be compared.
    chunks, headers = [], 0
    with path.open("rb") as file:
        while True:
            try:
                page = OggPage(file)
            except EOFError:
                return b"".join(chunks)
            if headers < 2:
                headers += len(page.packets) - (not page.complete)
            else:
                chunks.extend(page.packets)


def audio_hash(path):
    audio = opus_audio(path) if path.suffix.lower() == ".opus" else mp3_audio(path)
    return hashlib.sha256(audio).hexdigest()


def read_tags(path):
    """The fields a file already has, plus its length in seconds."""
    if path.suffix.lower() == ".opus":
        audio = OggOpus(path)
        found = {f: (audio.get("tracknumber" if f == "track" else f) or [""])[0] for f in FIELDS}
        found["artwork"] = bool(audio.get("metadata_block_picture"))
    else:
        audio = MP3(path)
        tags = audio.tags or ID3()
        found = {f: str(tags.get(frame.__name__, "")) for f, frame in FRAMES.items()}
        found["artwork"] = bool(tags.getall("APIC"))
    return {k: v for k, v in found.items() if v}, audio.info.length


def save_mp3(path, meta, art):
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    for field, frame in FRAMES.items():
        if meta.get(field):
            tags.setall(frame.__name__, [frame(encoding=3, text=str(meta[field]))])
    if art:
        tags.setall("APIC", [APIC(encoding=3, mime=art[1], type=3, desc="Cover", data=art[0])])
    tags.save(path, v2_version=4)


def save_opus(path, meta, art):
    audio = OggOpus(path)
    for field in FIELDS:
        if not meta.get(field):
            continue
        if field == "track":
            number, _, total = str(meta[field]).partition("/")
            audio["tracknumber"] = number
            if total:
                audio["tracktotal"] = total
        else:
            audio[field] = str(meta[field])
    if art:
        picture = Picture()
        picture.type, picture.desc, picture.mime, picture.data = 3, "Cover", art[1], art[0]
        audio["metadata_block_picture"] = base64.b64encode(picture.write()).decode()
    audio.save()


def write_tags(path, meta, art, backup):
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    before = audio_hash(path)
    try:
        (save_opus if path.suffix.lower() == ".opus" else save_mp3)(path, meta, art)
        if audio_hash(path) != before:
            raise ValueError("audio stream changed")
    except Exception:
        shutil.copy2(backup, path)
        raise


def find_override(path, root, files):
    """A song's manual values, and the folder its artwork path is relative to."""
    for file in files:
        if file.is_file():
            entries = json.loads(file.read_text())
            for key in (str(path.relative_to(root)), path.name):
                if key in entries:
                    return entries[key], file.parent
    return {}, root


def process(path, root, args, backup_dir, entry):
    files = [args.overrides] if args.overrides else [path.parent / "overrides.json", root / "overrides.json"]
    manual, base = find_override(path, root, files)
    skip_lookup = manual.get("skip_lookup")
    manual = {k: v for k, v in manual.items() if k != "skip_lookup" and v}
    existing, length = read_tags(path)

    def wanted(field):
        return args.overwrite or field in manual or not existing.get(field)

    # Almost no file has an ISRC, so a missing one alone is not worth a lookup.
    gaps = [f for f in FIELDS + ["artwork"] if f != "isrc" and wanted(f) and f not in manual]
    meta = {}
    if gaps and not skip_lookup:
        meta, entry["errors"] = lookup(path, length)
    meta.update(manual)
    new = {f: meta[f] for f in FIELDS if meta.get(f) and wanted(f) and str(meta[f]) != existing.get(f)}
    art = None
    if meta.get("artwork") and wanted("artwork"):
        try:
            art = load_artwork(meta["artwork"], base)
        except (OSError, ValueError) as error:
            entry["errors"].append(f"artwork: {error}")

    entry["metadata"] = new
    entry["artwork"] = bool(art)
    entry["source"] = meta.get("source")
    entry["missing"] = [f for f in FIELDS if not new.get(f) and not existing.get(f)]
    if not art and not existing.get("artwork"):
        entry["missing"].append("artwork")
    if new or art:
        if args.apply:
            write_tags(path, new, art, backup_dir / path.relative_to(root))
        entry["status"] = "tagged" if args.apply else "would tag"
    elif not gaps or meta:
        entry["status"] = "nothing to add"


def main():
    parser = argparse.ArgumentParser(
        description="Fill in missing tags on MP3 and Opus files from MusicBrainz and Deezer")
    parser.add_argument("directory", nargs="?", type=Path, default=DEFAULT_DIR,
                        help="searched with its subfolders (default: %(default)s)")
    parser.add_argument("--apply", action="store_true", help="write tags (default is a dry run)")
    parser.add_argument("--overwrite", action="store_true", help="also replace tags that are already set")
    parser.add_argument("--overrides", type=Path,
                        help="default: overrides.json next to the song, then in <directory>")
    parser.add_argument("--backup-dir", type=Path, default=Path.home() / ".local/share/tag-music/backups")
    parser.add_argument("--report", type=Path, default=Path("tag-report.json"))
    args = parser.parse_args()

    root = args.directory
    if not root.is_dir():
        sys.exit(f"Not a directory: {root}")
    if args.overrides and not args.overrides.is_file():
        sys.exit(f"Overrides file not found: {args.overrides}")
    backup_dir = args.backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    report = []

    for path in sorted(p for p in root.rglob("*") if p.suffix.lower() in SUFFIXES and p.is_file()):
        name = str(path.relative_to(root))
        entry = {"file": name, "status": "unmatched", "errors": []}
        report.append(entry)
        try:
            process(path, root, args, backup_dir, entry)
        except Exception as error:
            entry["status"] = "failed"
            entry["errors"].append(str(error))

        if entry["status"] == "nothing to add" and not entry["errors"]:
            continue
        print(f"\n{name}\n  status:  {entry['status']}")
        for field in FIELDS:
            if entry.get("metadata", {}).get(field):
                print(f"  {field}: {entry['metadata'][field]}")
        if entry.get("artwork"):
            print("  artwork: new cover")
        if entry.get("source"):
            print(f"  source: {entry['source']}")
        if entry.get("missing"):
            print(f"  missing: {', '.join(entry['missing'])}")
        for error in entry["errors"]:
            print(f"  error:   {error}")

    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    counts = {}
    for entry in report:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
    print(f"\n{len(report)} files: {summary or 'none found'}. Report: {args.report}")
    if backup_dir.exists():
        print(f"Backups: {backup_dir}")


if __name__ == "__main__":
    main()
