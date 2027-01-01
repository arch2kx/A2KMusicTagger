# A2KMusicTagger

Add songs to your music library, and fix their tags, covers and audio, with one command.

```
a2kmt add "<link>" -d Game_Music   # download a song into the library
a2kmt edit                         # search the library, change tags or cover by hand
a2kmt edit song.opus               # change one song by hand
a2kmt fill folder/                 # preview filling in missing tags, --apply to write
a2kmt audio song.opus "<link>"     # replace the sound, keep the tags and cover
a2kmt cover song.opus image.png    # replace the cover
```

`a2kmt` alone shows these examples, and `a2kmt add -h` explains one command.

`edit` and `fill` work on Opus and MP3 files. `add`, `audio` and `cover` work with Opus only.

## Installing

### With Nix

This brings everything it needs:

```
nix run github:arch2kx/A2KMusicTagger                # try it
nix profile install github:arch2kx/A2KMusicTagger    # install it
nix profile upgrade A2KMusicTagger                   # update it
```

### From source, on any other distro

First install what it uses. You need Python 3.11 or newer.

Arch, with an AUR helper such as `paru`:

```
paru -S --needed git python-mutagen python-questionary yt-dlp ffmpeg opustags deno
```

Debian 13, Ubuntu 24.04, or newer:

```
sudo apt install git python3-mutagen python3-questionary yt-dlp ffmpeg opustags
```

Fedora:

```
sudo dnf install git python3-mutagen python3-questionary yt-dlp ffmpeg-free opustags
```

Then clone it and link the command into your `PATH`:

```
git clone https://github.com/arch2kx/A2KMusicTagger
cd A2KMusicTagger
mkdir -p ~/.local/bin
ln -s "$PWD/a2kmt.py" ~/.local/bin/a2kmt
```

Keep the folder, since the command runs from it. `git pull` inside it updates. If `a2kmt` is not found, add `~/.local/bin` to your `PATH`.

If YouTube downloads fail, your distro's `yt-dlp` is probably too old, so [install a newer one](https://github.com/yt-dlp/yt-dlp/wiki/Installation). It also needs [Deno](https://deno.com) for YouTube.

On other distros, the packages to look for are:

- `mutagen` and `questionary`, Python packages used by `edit` and `fill`
- `yt-dlp` and `opustags`, used by `add`, `audio` and `cover`
- `ffmpeg`

## Setting the library folder

Put your folders in `~/.config/a2kmusictagger/config.toml`:

```
library = "~/Music/Library"
staging = "~/Music/New"
```

`staging` is where `add` puts songs when you don't give a folder. `A2K_MUSIC_LIBRARY` and `A2K_MUSIC_STAGING` override the file, and `--library` overrides both.

With a library set, files can be given relative to it from anywhere. Without one, everything still works with normal paths.

## Adding a song

```
a2kmt add "<link>" -d Game_Music --album "My Album" --genre "Game Music"
a2kmt add "<link>" cover.png -d Game_Music
```

The file is named `Artist - Title.opus`. Title, artist and date come from the link. The rest is set by the options:

| Option | What it does |
| --- | --- |
| `-d`, `--dest` | Folder inside the library, or any absolute path. Without it the file goes to `staging`, or the current folder if that isn't set. |
| `--album` | Album tag. Without it the album from YouTube Music is used. |
| `--albumartist` | Defaults to `Various Artists`. |
| `--genre` | Genre tag. Left out if not given. |

The link is stored in the `COMMENT` tag. If the file already exists nothing is downloaded.

Without an image, the square album art from the link is used, or the video thumbnail if there is none. Either way the cover is padded to a square using the color near the top left corner, and scaled down to 640px if it is bigger.

## Editing by hand

`a2kmt edit` opens a menu of the song's tags and cover. Nothing is looked up, and nothing is written until you choose Save. Empty a field to remove it.

Covers can be a file or a link. JPEG and PNG are used as they are, and other formats such as WebP are converted to JPEG.

## Filling in missing tags

`a2kmt fill` looks songs up on MusicBrainz and Deezer. Without `--apply` it only shows what it would change. Tags that are already set are kept unless you pass `--overwrite`.

Songs are looked up by their title and artist tags. If those are missing or find nothing, a filename like `Artist - Title` is used.

To set values yourself, put an `overrides.json` next to the song or in a folder above it, up to the library:

```json
{
  "Artist - Title.opus": {
    "album": "My Album",
    "track": "3/12",
    "artwork": "cover.png",
    "skip_lookup": true
  }
}
```

Keys are the filename, or the path relative to the `overrides.json`. `skip_lookup` uses only your values.

## Replacing audio and covers

`a2kmt audio` keeps the filename, tags and cover. `COMMENT` gets the new link, and ReplayGain tags are removed, since they describe the old audio.

`a2kmt cover` takes an image, or a link to get the thumbnail from.

Without a link or image, both use the link in the song's `COMMENT` tag.

## Backups

`edit`, `audio` and `fill --apply` copy the old file to `~/.local/share/tag-music/backups` first. `cover` does not.

## Development

```
nix develop
python -m unittest
```

`tag_music.py` and `ytm_add.py` do the work behind `a2kmt`. They can also be run on their own, as `tag-music` and `ytm-add`.

## License

[GPLv3](LICENSE)

Only download music you have the right to.
