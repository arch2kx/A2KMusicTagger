#!/usr/bin/env python3
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LIBRARY = Path.home() / "Music/Music/ArchKunMusicPlaylist"
STAGING = Path.home() / "Music/Upgrade/new"
MAX_COVER = 640


def run(cmd, capture=False):
    return subprocess.run(cmd, check=True, text=True, capture_output=capture)


def opustags(*args, capture=False):
    base = ["opustags"] if shutil.which("opustags") else ["nix", "shell", "nixpkgs#opustags", "-c", "opustags"]
    return run(base + list(args), capture)


def video_info(url):
    out = run(["yt-dlp", "--no-playlist", "--skip-download", "--dump-single-json", url], True).stdout
    return json.loads(out)


def download_audio(url, tmp):
    run(["yt-dlp", "--no-playlist", "-f", "bestaudio", "-x", "--audio-format", "opus",
         "-o", str(tmp / "audio.%(ext)s"), url])
    return tmp / "audio.opus"


def download_thumbnail(url, tmp):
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


def make_cover(cover_arg, url, tmp):
    if cover_arg:
        src = Path(cover_arg).expanduser()
        if not src.is_file():
            sys.exit(f"cover not found: {src}")
    else:
        src = download_thumbnail(url, tmp)
    dst = tmp / "cover.jpg"
    square_cover(src, dst)
    return dst


def replace_cover(target, cover_arg, url):
    target = Path(target).expanduser()
    if not target.is_file():
        sys.exit(f"not a file: {target}")
    if not cover_arg and not url:
        found = re.search(r"^COMMENT=(https?://\S+)", opustags(str(target), capture=True).stdout, re.M)
        if not found:
            sys.exit("no COMMENT link in the file, pass a cover or a link")
        url = found.group(1)
    with tempfile.TemporaryDirectory() as t:
        cover = make_cover(cover_arg, url, Path(t))
        opustags("-i", "--set-cover", str(cover), str(target))
    print(f"cover replaced: {target}")


def add_track(args):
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
    folder = LIBRARY / args.dest if args.dest else STAGING
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (re.sub(r'[\\/:*?"<>|]', "_", f"{artist} - {title}") + ".opus")
    if target.exists():
        sys.exit(f"already exists: {target}")
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        cover = make_cover(args.cover, args.url, tmp)
        audio = download_audio(args.url, tmp)
        sets = [x for k, v in tags.items() if v for x in ("-s", f"{k}={v}")]
        opustags("-i", "-D", *sets, "--set-cover", str(cover), str(audio))
        shutil.move(str(audio), target)
    print(f"added: {target}")


def main():
    p = argparse.ArgumentParser(description="Add a YouTube Music track to the library, or swap a cover.")
    p.add_argument("url", nargs="?", help="YouTube Music link")
    p.add_argument("cover", nargs="?", help="optional image to embed, otherwise the cover comes from the link")
    p.add_argument("-d", "--dest", help=f"folder under the library, default is {STAGING}")
    p.add_argument("--album", help="override the album tag")
    p.add_argument("--albumartist", default="Various Artists")
    p.add_argument("--genre")
    p.add_argument("--replace", metavar="FILE", help="only swap the cover of an existing .opus")
    args = p.parse_args()
    if args.replace:
        if args.url and Path(args.url).expanduser().is_file():
            args.url, args.cover = None, args.url
        replace_cover(args.replace, args.cover, args.url)
    elif args.url:
        add_track(args)
    else:
        p.error("give a link, or --replace FILE")


main()
