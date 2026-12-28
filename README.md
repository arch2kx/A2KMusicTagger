# tagger

Small scripts for keeping my music library tidy.

```
a2kmt add "<link>" -d Vocaloid     # download a song into the library
a2kmt edit                         # search the library, change tags or cover by hand
a2kmt fill folder/                 # preview filling in missing tags, --apply to write
a2kmt audio song.opus "<link>"     # replace the sound, keep the tags and cover
a2kmt cover song.opus image.png    # replace the cover
```

`a2kmt` alone shows all of this, and `a2kmt add -h` explains one command. Files can be normal paths or relative to the library.

## Installing

With Nix, which brings everything the scripts need:

```
nix profile install .                   # adds the a2kmt command
nix profile upgrade A2KMusicTagger      # after changing the scripts
nix run . -- edit song.opus             # without installing
nix develop                             # a shell for running the scripts directly
```

Without Nix, run `python a2kmt.py`. The packages and programs it needs are listed below.

## Where the library is

Put the folders in `~/.config/a2kmusictagger/config.toml`:

```
library = "~/Music/Music/ArchKunMusicPlaylist"
staging = "~/Music/Upgrade/new"
```

`A2K_MUSIC_LIBRARY` and `A2K_MUSIC_STAGING` override the file, and `--library` overrides both. Everything works without a library set, as long as you give full locations. Keep `music_paths.py` next to the scripts, since both use it.

The sections below describe the two scripts behind `a2kmt`. They still work on their own, as `ytm-add` and `tag-music`.

## ytm_add.py (a2kmt add, audio, cover)

Downloads a YouTube Music track as Opus, tags it, embeds a cover, and puts it in the library. It can also swap the cover on a file that is already there.

Needs `yt-dlp` and `ffmpeg`. `opustags` is used too, and if it isn't installed the script runs it through `nix shell nixpkgs#opustags`.

### Add a track

```
python ytm_add.py <link> -d Game_Music/Ongeki --album "Game Music: Ongeki" --genre "Game Music"
```

The file is named `Artist - Title.opus`. Title, artist and date come from the link. Everything else is set by the options, or left blank:

| Option | What it does |
| --- | --- |
| `-d`, `--dest` | Folder inside the library, or any absolute path. Without it the file goes to `staging`, or the current folder if that isn't set. |
| `--album` | Album tag. Without it the album from YouTube Music is used. |
| `--albumartist` | Defaults to `Various Artists`. |
| `--genre` | Genre tag. Left out if not given. |

The link is stored in the `COMMENT` tag. Track numbers and ReplayGain are not set. If the file already exists the script stops instead of overwriting it.

### Use your own cover

Put an image after the link:

```
python ytm_add.py <link> ~/Pictures/cover.png -d Game_Music/Ongeki
```

Without an image, the thumbnail from the link is used. Either way the cover is padded to a square using the color near the top left corner, and scaled down to 640px if it is bigger.

### Replace a cover

```
python ytm_add.py --replace "Game_Music/Ongeki/Artifact - Daredevil Glaive.opus"
python ytm_add.py --replace "path/to/file.opus" cover.png
```

The file can be a normal path or relative to the library. The first form reads the link from the file's `COMMENT` tag and fetches the thumbnail again. The second embeds the image you give it. Only the cover changes, the other tags are left alone.

### Replace the audio

```
python ytm_add.py --replace-audio "path/to/file.opus" <link>
```

Swaps the sound for the one at the link. The filename, tags and cover stay, except that `COMMENT` gets the new link and ReplayGain tags are removed, since they describe the old audio. The old file is backed up to `~/.local/share/tag-music/backups`. Without a link, the one in `COMMENT` is downloaded again.

After adding or replacing, sync the library to the server and refresh the item's metadata in Jellyfin, with "Replace existing images" ticked if the old cover is cached.

## tag_music.py (a2kmt edit, fill)

Fills in missing tags and covers on Opus and MP3 files, looking them up on MusicBrainz and Deezer. It needs the `mutagen` Python package, and `questionary` for `--edit`.

```
python tag_music.py                           # the whole library
python tag_music.py song.mp3 ~/Downloads/new  # any mix of files and folders
python tag_music.py --apply song.mp3          # write the changes
```

Folders include their subfolders. Without `--apply` it only shows what it would change. Tags that are already set are kept unless you pass `--overwrite`.

Songs are looked up by their title and artist tags. If those are missing or find nothing, a filename like `Artist - Title` is used.

If a service is busy, the request is tried again up to three times, waiting longer each time.

### Edit by hand

```
python tag_music.py --edit song.opus   # one song
python tag_music.py --edit             # search the library for a song
```

This opens a menu of the song's tags and cover. Nothing is looked up, and nothing is written until you choose Save. Empty a field to remove it. The old file is backed up first.

Covers can be a file or a link. JPEG and PNG are used as they are, and other formats such as WebP are converted to JPEG with `ffmpeg`.

### Overrides

An `overrides.json` sets values by hand. It is looked for next to the song, then in each folder above it, up to the library or the folder you gave. Keys are the filename, or the path relative to the `overrides.json`.

The report and backups go in `~/.local/share/tag-music`. Change that with `--report` and `--backup-dir`. Backups keep the full path of the original file.

## Tests

```
python -m unittest
```
