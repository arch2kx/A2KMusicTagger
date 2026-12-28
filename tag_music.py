#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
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

from music_paths import DATA_DIR, absolute, library_help, setting

USER_AGENT = "A2KMusicTagger/1.0 (https://github.com/arch2kx/A2KMusicTagger)"
MB = "https://musicbrainz.org/ws/2"
DEEZER = "https://api.deezer.com"
FIELDS = ["title", "artist", "album", "albumartist", "genre", "date", "track", "isrc"]
FRAMES = {"title": TIT2, "artist": TPE1, "album": TALB, "albumartist": TPE2,
          "genre": TCON, "date": TDRC, "track": TRCK, "isrc": TSRC}
SUFFIXES = (".mp3", ".opus")
BUSY = (429, 500, 502, 503, 504)
RETRY_WAITS = (2, 4, 8)
MAX_WAIT = 30

last_mb_call = 0.0


def download(url):
    """Get a URL, trying again when the server says it is busy."""
    global last_mb_call
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for wait in (*RETRY_WAITS, None):
        if url.startswith(MB):
            time.sleep(max(0.0, 1.1 - (time.time() - last_mb_call)))
            last_mb_call = time.time()
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code not in BUSY or wait is None:
                raise
            asked = error.headers.get("Retry-After") or ""
            error.close()
            time.sleep(min(MAX_WAIT, max(wait, int(asked) if asked.isdecimal() else 0)))


def fetch(url, binary=False):
    data = download(url)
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
    return split_artists(artists), title.strip()


def split_artists(text):
    parts = re.split(r"[,&;\0]|\s[(\[]?(?:feat|ft)\b\.?", text, flags=re.I)
    parts = [p if "(" in p or "[" in p else p.rstrip(" )]") for p in parts]
    names = [p.strip() for p in parts if p.strip()]
    # The whole text too, for names like "Earth, Wind & Fire".
    return names + [text.strip()] if len(names) > 1 else names


def search_terms(path, existing):
    """What to look up, best guess first: the file's own tags, then its name."""
    terms = []
    if existing.get("title") and existing.get("artist"):
        terms.append((split_artists(existing["artist"]), existing["title"]))
    terms.append(parse_filename(path))
    unique = {}
    for artists, title in terms:
        if artists and normalize(title):
            unique.setdefault((normalize(artists[0]), normalize(title)), (artists, title))
    return list(unique.values())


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


def lookup(path, existing, length):
    terms = search_terms(path, existing)
    if not terms:
        return {}, ["no title and artist tags, and filename is not 'Artist - Title'"]
    errors = []
    for artists, title in terms:
        meta, failed = lookup_terms(title, artists, length)
        errors += [e for e in failed if e not in errors]
        if meta:
            return meta, errors
    return {}, errors


def lookup_terms(title, artists, length):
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


def to_jpeg(data):
    """Convert WebP and other images, whatever their filename says."""
    if not shutil.which("ffmpeg"):
        raise ValueError("not a JPEG or PNG image, and ffmpeg is not installed to convert it")
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "source", Path(folder) / "cover.jpg"
        source.write_bytes(data)
        done = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "file", "-i", str(source),
                               "-frames:v", "1", "-q:v", "2", str(target)],
                              stdin=subprocess.DEVNULL, capture_output=True)
        if done.returncode or not target.is_file():
            raise ValueError("not an image that can be read")
        return target.read_bytes()


def load_artwork(location, base):
    if location.startswith(("http://", "https://")):
        data = fetch(location, binary=True)
    else:
        data = (base / Path(location).expanduser()).read_bytes()
    if data.startswith(b"\xff\xd8\xff"):
        return data, "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return data, "image/png"
    return to_jpeg(data), "image/jpeg"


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
        if meta.get(field) == "":
            tags.delall(frame.__name__)
        elif meta.get(field):
            tags.setall(frame.__name__, [frame(encoding=3, text=str(meta[field]))])
    if art:
        tags.setall("APIC", [APIC(encoding=3, mime=art[1], type=3, desc="Cover", data=art[0])])
    tags.save(path, v2_version=4)


def save_opus(path, meta, art):
    audio = OggOpus(path)
    for field in FIELDS:
        if meta.get(field) == "":
            for key in ("tracknumber", "tracktotal") if field == "track" else (field,):
                audio.pop(key, None)
            continue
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
    """Set these fields, keeping the others. An empty string removes a field."""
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


def override_files(path, root, library):
    """overrides.json next to the song, then in each folder above it, up to the library or root."""
    top = library if library and path.is_relative_to(library) else root
    folders = [f for f in path.parents if f.is_relative_to(top)]
    return [folder / "overrides.json" for folder in folders]


def find_override(path, root, files):
    """A song's manual values, and the folder its artwork path is relative to."""
    for file in files:
        if file.is_file():
            entries = json.loads(file.read_text(encoding="utf-8"))
            keys = [str(path.relative_to(base)) for base in (file.parent, root) if path.is_relative_to(base)]
            for key in keys + [path.name]:
                if key in entries:
                    return entries[key], file.parent
    return {}, root


def collect(paths):
    """Every song in the given files and folders, once each, with the folder it was found from."""
    songs, seen = [], set()
    for path in paths:
        if path.is_dir():
            found, root = sorted(p for p in path.rglob("*") if p.suffix.lower() in SUFFIXES and p.is_file()), path
        elif path.suffix.lower() in SUFFIXES:
            found, root = [path], path.parent
        else:
            print(f"Skipping, not MP3 or Opus: {path}", file=sys.stderr)
            continue
        for song in found:
            real = song.resolve()
            if real not in seen:
                seen.add(real)
                songs.append((song, root))
    return songs


def display_name(path, root, library):
    base = library if library and path.is_relative_to(library) else root
    return str(path.relative_to(base))


def process(path, root, library, args, backup_dir, entry):
    files = [args.overrides] if args.overrides else override_files(path, root, library)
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
        meta, entry["errors"] = lookup(path, existing, length)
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
            write_tags(path, new, art, backup_dir / path.relative_to(path.anchor))
        entry["status"] = "tagged" if args.apply else "would tag"
    elif not gaps or meta:
        entry["status"] = "nothing to add"


def edit_song(path, name, backup_root):
    """Menu for changing one song by hand. Nothing is written until Save."""
    import questionary
    from questionary import Choice, Separator

    existing, _ = read_tags(path)
    changes, art, art_name, choice = {}, None, "", None
    while True:
        choices = []
        for field in FIELDS:
            value = changes.get(field, existing.get(field, ""))
            choices.append(Choice(f"{'*' if field in changes else ' '} {field:<12} {value or '-'}", field))
        cover = art_name or ("yes" if existing.get("artwork") else "-")
        choices += [Choice(f"{'*' if art else ' '} {'cover':<12} {cover}", "artwork"), Separator(),
                    Choice("Save", "save"), Choice("Cancel", "cancel")]
        choice = questionary.select(name, choices=choices, default=choice,
                                    instruction="(enter to change, * = changed)").ask()
        if choice in (None, "cancel"):
            print("Nothing changed.")
            return
        if choice == "save":
            if not changes and not art:
                print("Nothing changed.")
                return
            backup = backup_root / datetime.now().strftime("%Y%m%d-%H%M%S-%f") / path.relative_to(path.anchor)
            try:
                write_tags(path, changes, art, backup)
            except Exception as error:
                print(f"Not saved: {error}")
                continue
            print(f"Saved. Backup: {backup}")
            return
        if choice == "artwork":
            location = questionary.path("Cover image, file or link (empty to keep):").ask()
            location = (location or "").strip().strip("'\"")
            if location:
                try:
                    art, art_name = load_artwork(location, Path.cwd()), location
                except (OSError, ValueError) as error:
                    print(f"Cannot use that cover: {error}")
            continue
        old = existing.get(choice, "")
        value = questionary.text(f"{choice} (empty to remove):", default=changes.get(choice, old)).ask()
        if value is None:
            continue
        if value.strip() == old:
            changes.pop(choice, None)
        else:
            changes[choice] = value.strip()


def edit(songs, library, backup_root):
    try:
        import questionary
    except ImportError:
        sys.exit("--edit needs the questionary Python package")
    if not sys.stdin.isatty():
        sys.exit("--edit needs a terminal")
    names = {path: display_name(path, root, library) for path, root in songs}
    if len(names) == 1:
        for path, name in names.items():
            edit_song(path, name, backup_root)
        return
    choices = [questionary.Choice(name, path) for path, name in names.items()]
    path = None
    while True:
        path = questionary.select("Song to edit", choices=choices, default=path, use_search_filter=True,
                                  use_jk_keys=False, instruction="(type to search, ctrl-c to quit)").ask()
        if path is None:
            return
        try:
            edit_song(path, names[path], backup_root)
        except Exception as error:
            print(f"Cannot edit {names[path]}: {error}")


def main():
    parser = argparse.ArgumentParser(
        description="Fill in missing tags on MP3 and Opus files from MusicBrainz and Deezer")
    parser.add_argument("paths", nargs="*", type=absolute, metavar="PATH",
                        help="files, or folders searched with their subfolders (default: the library)")
    parser.add_argument("--library", metavar="DIR", help=library_help())
    parser.add_argument("--edit", action="store_true",
                        help="change tags and covers by hand in a menu, without looking anything up")
    parser.add_argument("--apply", action="store_true", help="write tags (default is a dry run)")
    parser.add_argument("--overwrite", action="store_true", help="also replace tags that are already set")
    parser.add_argument("--overrides", type=absolute,
                        help="default: overrides.json next to the song, then in the folders above it")
    parser.add_argument("--backup-dir", type=absolute, default=DATA_DIR / "backups",
                        help="default: %(default)s")
    parser.add_argument("--report", type=absolute, default=DATA_DIR / "tag-report.json",
                        help="default: %(default)s")
    run(parser.parse_args())


def run(args):
    library = setting("library", args.library)
    paths = args.paths or ([library] if library else [])
    if not paths:
        sys.exit("Give files or folders, or set the library (see --library)")
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        sys.exit(f"Not found: {', '.join(missing)}")
    if args.edit:
        songs = collect(paths)
        if not songs:
            sys.exit("No MP3 or Opus files found")
        edit(songs, library, args.backup_dir)
        return
    if args.overrides and not args.overrides.is_file():
        sys.exit(f"Overrides file not found: {args.overrides}")
    backup_dir = args.backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    report = []

    for path, root in collect(paths):
        name = display_name(path, root, library)
        entry = {"file": name, "path": str(path), "status": "unmatched", "errors": []}
        report.append(entry)
        try:
            process(path, root, library, args, backup_dir, entry)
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

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    counts = {}
    for entry in report:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
    print(f"\n{len(report)} files: {summary or 'none found'}. Report: {args.report}")
    if backup_dir.exists():
        print(f"Backups: {backup_dir}")


if __name__ == "__main__":
    main()
