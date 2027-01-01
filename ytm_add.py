#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

from music_paths import DATA_DIR, absolute, library_help, setting

MAX_COVER = 640
# Loudness values measured on the old audio, wrong for the new one.
GAIN_TAGS = re.compile(r"(R128_|REPLAYGAIN_)", re.I)


def run(cmd, capture=False, text_in=None):
    return subprocess.run(cmd, check=True, text=True, capture_output=capture, input=text_in)


def need(*tools):
    """Stop before any work is done if a program is missing."""
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        sys.exit(f"not installed: {', '.join(missing)}. Install with your package manager, see Installing in the README")


def opustags(*args, capture=False, text_in=None):
    return run(["opustags", *args], capture, text_in)


def video_info(url):
    out = run(["yt-dlp", "--no-playlist", "--skip-download", "--dump-single-json", url], True).stdout
    return json.loads(out)


def download_audio(url, tmp):
    run(["yt-dlp", "--no-playlist", "-f", "bestaudio", "-x", "--audio-format", "opus",
         "-o", str(tmp / "audio.%(ext)s"), url])
    return tmp / "audio.opus"


def download_thumbnail(url, tmp, info):
    """The square album art if there is any. Video frames of it have bars on the sides."""
    square = [t for t in info.get("thumbnails") or [] if t.get("width") and t["width"] == t.get("height")]
    if square:
        art = tmp / "thumb"
        with urllib.request.urlopen(max(square, key=lambda t: t["width"])["url"], timeout=30) as reply:
            art.write_bytes(reply.read())
        return art
    run(["yt-dlp", "--no-playlist", "--skip-download", "--write-thumbnail",
         "--convert-thumbnails", "jpg", "-o", str(tmp / "thumb"), url])
    return tmp / "thumb.jpg"


def square_cover(src, dst):
    probe = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=width,height", "-of", "csv=p=0", str(src)], True).stdout
    w, h = (int(n) for n in probe.strip().split(",")[:2])
    side = max(w, h)
    filters = []
    if w != h:
        sample = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(src), "-vf",
             f"format=rgb24,crop=1:1:{min(20, w - 1)}:{min(20, h - 1)}",
             "-frames:v", "1", "-f", "rawvideo", "-"],
            check=True, capture_output=True).stdout
        filters.append(f"pad={side}:{side}:(ow-iw)/2:(oh-ih)/2:color=0x{sample[:3].hex()}")
    if side > MAX_COVER:
        filters.append(f"scale={MAX_COVER}:{MAX_COVER}:flags=lanczos")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src)]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    run(cmd + ["-frames:v", "1", "-q:v", "2", str(dst)])


def make_cover(cover_arg, url, tmp, info=None):
    if cover_arg:
        src = Path(cover_arg).expanduser()
        if not src.is_file():
            sys.exit(f"cover not found: {src}")
    else:
        src = download_thumbnail(url, tmp, info or video_info(url))
    dst = tmp / "cover.jpg"
    square_cover(src, dst)
    return dst


def find_target(name, library):
    """A file given as a normal path, or relative to the library."""
    target = absolute(name)
    if not target.is_file() and library:
        inside = library / Path(name).expanduser()
        if inside.is_file():
            return inside
    if not target.is_file():
        sys.exit(f"not a file: {target}")
    return target


def destination(dest, library):
    """-d inside the library, or anywhere if absolute. Without it: staging, then the current folder."""
    if not dest:
        return setting("staging") or Path.cwd()
    folder = Path(dest).expanduser()
    if folder.is_absolute():
        return folder
    if not library:
        sys.exit("-d is relative to the library, which is not set. Use an absolute path, or see --library")
    return library / folder


def comment_link(target):
    found = re.search(r"^COMMENT=(https?://\S+)", opustags(str(target), capture=True).stdout, re.M | re.I)
    return found.group(1) if found else None


def duration(path):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                      str(path)], True).stdout)


def replace_audio(target, url):
    """Swap the sound for the one at url. Tags and cover stay, COMMENT gets the new link."""
    if target.suffix.lower() != ".opus":
        sys.exit("--replace-audio only works on .opus files")
    need("yt-dlp", "ffmpeg", "ffprobe", "opustags")
    url = url or comment_link(target)
    if not url:
        sys.exit("no COMMENT link in the file, pass a link")
    target = target.resolve()
    info = video_info(url)
    link = info.get("webpage_url") or url
    if info.get("extractor_key") == "Youtube":
        link = f"https://music.youtube.com/watch?v={info['id']}"
    with tempfile.TemporaryDirectory() as t:
        audio = download_audio(url, Path(t))
        # Continuation lines of a multi-line value start with a tab.
        fields = re.split(r"\n(?!\t)", opustags(str(target), capture=True).stdout.rstrip("\n"))
        kept = [f for f in fields if f and not GAIN_TAGS.match(f)]
        opustags("-i", "-S", str(audio), text_in="\n".join(kept) + "\n")
        opustags("-i", "-s", f"COMMENT={link}", str(audio))
        old, new = duration(target), duration(audio)

        backup = DATA_DIR / "backups" / datetime.now().strftime("%Y%m%d-%H%M%S-%f") / target.relative_to(target.anchor)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
        # Copy next to the target first, so an interrupted copy cannot damage it.
        part = target.with_name(f".{target.name}.part")
        try:
            shutil.copyfile(audio, part)
            shutil.copymode(target, part)
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    print(f"audio replaced: {target}\nlength: {old:.0f}s -> {new:.0f}s\nbackup: {backup}")
    if abs(old - new) > 5:
        print("warning: the length changed a lot, check that it is the right song")


def replace_cover(target, cover_arg, url):
    need("ffmpeg", "ffprobe", "opustags", *([] if cover_arg else ["yt-dlp"]))
    if not cover_arg and not url:
        url = comment_link(target)
        if not url:
            sys.exit("no COMMENT link in the file, pass a cover or a link")
    with tempfile.TemporaryDirectory() as t:
        cover = make_cover(cover_arg, url, Path(t))
        opustags("-i", "--set-cover", str(cover), str(target))
    print(f"cover replaced: {target}")


def add_track(args, library):
    need("yt-dlp", "ffmpeg", "ffprobe", "opustags")
    folder = destination(args.dest, library)
    info = video_info(args.url)
    title = info.get("track") or info["title"]
    artist = info.get("artist") or ", ".join(info.get("artists") or []) or info.get("uploader", "").removesuffix(" - Topic")
    released = info.get("release_date") or info.get("upload_date") or ""
    date = f"{released[:4]}-{released[4:6]}-{released[6:8]}" if len(released) == 8 else str(info.get("release_year") or "")
    tags = {
        "TITLE": title,
        "ARTIST": artist,
        "ALBUM": args.album or info.get("album") or "",
        "ALBUMARTIST": args.albumartist,
        "GENRE": args.genre or "",
        "DATE": date,
        "DISCNUMBER": "1",
        "DISCTOTAL": "1",
        "COMMENT": f"https://music.youtube.com/watch?v={info['id']}",
    }
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (re.sub(r'[\\/:*?"<>|]', "_", f"{artist} - {title}") + ".opus")
    if target.exists():
        sys.exit(f"already exists: {target}")
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        cover = make_cover(args.cover, args.url, tmp, info)
        audio = download_audio(args.url, tmp)
        sets = [x for k, v in tags.items() if v for x in ("-s", f"{k}={v}")]
        opustags("-i", "-D", *sets, "--set-cover", str(cover), str(audio))
        shutil.move(str(audio), target)
    print(f"added: {target}")


def add_options(p, link_required=False):
    p.add_argument("url", nargs=None if link_required else "?", help="YouTube Music link")
    p.add_argument("cover", nargs="?", help="optional image to embed, otherwise the cover comes from the link")
    p.add_argument("-d", "--dest", help="folder under the library, or any absolute path "
                   "(default: $A2K_MUSIC_STAGING, then staging in the config file, then the current folder)")
    p.add_argument("--album", help="override the album tag")
    p.add_argument("--albumartist", default="Various Artists")
    p.add_argument("--genre")


def main():
    p = argparse.ArgumentParser(description="Add a YouTube Music track to the library, or swap a cover.")
    add_options(p)
    p.add_argument("--library", metavar="DIR", help=library_help())
    swap = p.add_mutually_exclusive_group()
    swap.add_argument("--replace", metavar="FILE", help="only swap the cover of an existing .opus")
    swap.add_argument("--replace-audio", metavar="FILE",
                      help="only swap the sound of an existing .opus, keeping its tags and cover")
    args = p.parse_args()
    library = setting("library", args.library)
    if args.replace_audio:
        if args.cover:
            p.error("--replace-audio keeps the cover, use --replace to change it")
        replace_audio(find_target(args.replace_audio, library), args.url)
    elif args.replace:
        if args.url and Path(args.url).expanduser().is_file():
            args.url, args.cover = None, args.url
        replace_cover(find_target(args.replace, library), args.cover, args.url)
    elif args.url:
        add_track(args, library)
    else:
        p.error("give a link, or --replace or --replace-audio with a file")


if __name__ == "__main__":
    main()
