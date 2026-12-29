#!/usr/bin/env python3
"""One command for everything: a2kmt add, edit, fill, audio, cover."""
import argparse
import subprocess
import sys
from pathlib import Path

import ytm_add
from music_paths import DATA_DIR, absolute, library_help, setting

EXAMPLES = """\
examples:
  a2kmt add "<link>" -d Vocaloid     download a song into the library
  a2kmt edit                         search the library, change tags or cover by hand
  a2kmt edit song.opus               change one song by hand
  a2kmt fill folder/                 preview filling in missing tags from the internet
  a2kmt fill --apply folder/         fill them in for real
  a2kmt audio song.opus "<link>"     replace the sound, keep the tags and cover
  a2kmt cover song.opus              fetch the cover again from the song's own link
  a2kmt cover song.opus image.png    replace the cover

Files can be normal paths, or relative to the library.
More about one of them: a2kmt add -h
"""


def in_library(name, library):
    """A path as given, or inside the library if it only exists there."""
    path = absolute(name)
    if not path.exists() and library and (library / Path(name).expanduser()).exists():
        return library / Path(name).expanduser()
    return path


def add(args, library):
    ytm_add.add_track(args, library)


def edit(args, library):
    tags(args, library, edit=True, apply=False, overwrite=False, overrides=None, report=None)


def fill(args, library):
    tags(args, library, edit=False)


def tags(args, library, **options):
    import tag_music  # needs mutagen, which the other commands do not
    vars(args).update(options, paths=[in_library(p, library) for p in args.paths])
    tag_music.run(args)


def audio(args, library):
    ytm_add.replace_audio(ytm_add.find_target(args.file, library), args.link)


def cover(args, library):
    image, link = args.image, None
    if image and image.startswith(("http://", "https://")):
        image, link = None, image
    target = ytm_add.find_target(args.file, library)
    if target.suffix.lower() != ".opus":
        sys.exit("a2kmt cover only works on .opus files, use a2kmt edit instead")
    ytm_add.replace_cover(target, image, link)


def build_parser():
    parser = argparse.ArgumentParser(prog="a2kmt", description="Add songs and fix their tags, covers and audio.",
                                     epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(title="commands", metavar="COMMAND")

    def command(function, summary):
        p = commands.add_parser(function.__name__, help=summary, description=summary)
        p.set_defaults(function=function)
        p.add_argument("--library", metavar="DIR", help=library_help())
        return p

    p = command(add, "download a song from a link into the library")
    ytm_add.add_options(p, link_required=True)

    p = command(edit, "change tags and cover by hand in a menu")
    p.add_argument("paths", nargs="*", metavar="PATH", help="songs or folders (default: the library)")
    p.add_argument("--backup-dir", type=absolute, default=DATA_DIR / "backups", help="default: %(default)s")

    p = command(fill, "fill in missing tags and covers from MusicBrainz and Deezer")
    p.add_argument("paths", nargs="*", metavar="PATH", help="songs or folders (default: the library)")
    p.add_argument("--apply", action="store_true", help="write the changes (default is a preview)")
    p.add_argument("--overwrite", action="store_true", help="also replace tags that are already set")
    p.add_argument("--overrides", type=absolute, metavar="FILE",
                   help="default: overrides.json next to the song, then in the folders above it")
    p.add_argument("--backup-dir", type=absolute, default=DATA_DIR / "backups", help="default: %(default)s")
    p.add_argument("--report", type=absolute, default=DATA_DIR / "tag-report.json", help="default: %(default)s")

    p = command(audio, "replace a song's sound, keeping its tags and cover")
    p.add_argument("file", help=".opus file, it is backed up first")
    p.add_argument("link", nargs="?", help="where to get the sound (default: the link in the song's COMMENT tag)")

    p = command(cover, "replace a song's cover")
    p.add_argument("file", help=".opus file")
    p.add_argument("image", nargs="?", metavar="IMAGE_OR_LINK",
                   help="image file, or a video link to take the thumbnail from "
                        "(default: the link in the song's COMMENT tag)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "function"):
        parser.print_help()
        return
    try:
        args.function(args, setting("library", args.library))
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        sys.exit(f"{error.cmd[0]} failed")
    except ModuleNotFoundError as error:
        sys.exit(f"Python package not installed: {error.name}. See Installing in the README")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
