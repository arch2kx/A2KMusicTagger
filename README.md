# tagger

Small scripts for keeping my music library tidy. The library lives in `~/Music/Music/ArchKunMusicPlaylist`.

## ytm_add.py

Downloads a YouTube Music track as Opus, tags it, embeds a cover, and puts it in the library. It can also swap the cover on a file that is already there.

Needs `yt-dlp` and `ffmpeg`. `opustags` is used too, and if it isn't installed the script runs it through `nix shell nixpkgs#opustags`.

### Add a track

```
python ytm_add.py <link> -d Game_Music/Ongeki --album "Game Music: Ongeki" --genre "Game Music"
```

The file is named `Artist - Title.opus`. Title, artist and date come from the link. Everything else is set by the options, or left blank:

| Option | What it does |
| --- | --- |
| `-d`, `--dest` | Folder inside the library. Without it the file goes to `~/Music/Upgrade/new`. |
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

The first form reads the link from the file's `COMMENT` tag and fetches the thumbnail again. The second embeds the image you give it. Only the cover changes, the other tags are left alone.

After adding or replacing, sync the library to the server and refresh the item's metadata in Jellyfin, with "Replace existing images" ticked if the old cover is cached.

## tag_music.py

Fills in missing tags and covers on Opus and MP3 files, looking them up on MusicBrainz and Deezer. It goes through the whole library, or the folder you give it, including subfolders. Without `--apply` it only shows what it would change. Tags that are already set are kept unless you pass `--overwrite`. It needs the `mutagen` Python package.
