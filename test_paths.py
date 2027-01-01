import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import a2kmt
import music_paths
import tag_music
import ytm_add

FOUND = {"title": "Song", "artist": "Band", "album": "Record", "source": "test"}


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        clean = {k: v for k, v in os.environ.items() if not k.startswith("A2K_MUSIC_")}
        for patch in (mock.patch.dict(os.environ, clean, clear=True),
                      mock.patch.object(music_paths, "CONFIG", self.dir / "config.toml"),
                      mock.patch.object(tag_music, "fetch", side_effect=AssertionError("network used"))):
            patch.start()
            self.addCleanup(patch.stop)

    def song(self, name, **tags):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-ar", "48000",
                        *[x for k, v in tags.items() for x in ("-metadata", f"{k}={v}")], str(path)], check=True)
        return path

    def tag(self, *args, found=FOUND):
        """Run tag_music with a fake provider. Returns the report and the searches made."""
        searches = []

        def provider(title, artists, length):
            searches.append((artists[0], title))
            return dict(found) if found and title == found["title"] else None

        report = self.dir / "out/report.json"
        argv = ["tag_music.py", *map(str, args), "--report", str(report), "--backup-dir", str(self.dir / "backups")]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(tag_music, "from_musicbrainz", provider), \
                mock.patch.object(tag_music, "from_deezer", return_value=None, __name__="from_deezer"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            tag_music.main()
        return json.loads(report.read_text()), searches


class Settings(Base):
    def test_order(self):
        self.assertIsNone(music_paths.setting("library"))
        music_paths.CONFIG.write_text('library = "~/from-config"')
        self.assertEqual(music_paths.setting("library"), Path.home() / "from-config")
        os.environ["A2K_MUSIC_LIBRARY"] = "/from-env"
        self.assertEqual(music_paths.setting("library"), Path("/from-env"))
        self.assertEqual(music_paths.setting("library", "/from-option"), Path("/from-option"))

    def test_bad_config_exits(self):
        for text in ("library = oops", "library = 3"):
            music_paths.CONFIG.write_text(text)
            with self.assertRaises(SystemExit):
                music_paths.setting("library")


class Tagging(Base):
    def test_files_and_folders_once_each(self):
        one = self.song("a/Band - Song.mp3")
        two = self.song("b/sub/Band - Song.opus")
        (self.dir / "a/notes.txt").write_text("x")
        report, _ = self.tag(one, self.dir / "b", two, self.dir / "a/notes.txt")
        self.assertEqual([e["path"] for e in report], [str(one), str(two)])

    def test_same_names_in_two_folders_keep_separate_backups(self):
        songs = [self.song("a/Band - Song.mp3", genre="A"), self.song("b/Band - Song.mp3", genre="B")]
        originals = [s.read_bytes() for s in songs]
        report, _ = self.tag("--apply", self.dir / "a", self.dir / "b")
        self.assertEqual([e["status"] for e in report], ["tagged", "tagged"])
        backups = sorted((self.dir / "backups").rglob("*.mp3"))
        self.assertEqual([b.read_bytes() for b in backups], originals)
        self.assertEqual([tag_music.read_tags(s)[0]["album"] for s in songs], ["Record", "Record"])

    def test_dry_run_changes_nothing(self):
        song = self.song("Band - Song.opus")
        before = song.read_bytes()
        report, _ = self.tag(song)
        self.assertEqual(report[0]["status"], "would tag")
        self.assertEqual(song.read_bytes(), before)

    def test_tags_used_when_filename_is_useless(self):
        for name in ("01 whatever.mp3", "01 whatever.opus"):
            report, searches = self.tag(self.song(name, title="Song", artist="Band"))
            self.assertEqual(searches, [("Band", "Song")])
            self.assertEqual(report[0]["metadata"]["album"], "Record")

    def test_filename_used_when_tags_find_nothing(self):
        report, searches = self.tag(self.song("Band - Song.mp3", title="Track 1", artist="Unknown"))
        self.assertEqual(searches, [("Unknown", "Track 1"), ("Band", "Song")])
        self.assertEqual(report[0]["status"], "would tag")

    def test_same_tags_and_filename_searched_once(self):
        _, searches = self.tag(self.song("Band - Song.mp3", title="Song", artist="Band"), found=None)
        self.assertEqual(len(searches), 1)

    def test_no_library_and_no_paths(self):
        with self.assertRaises(SystemExit):
            self.tag()

    def test_library_option(self):
        self.song("lib/x/Band - Song.mp3")
        report, _ = self.tag("--library", self.dir / "lib")
        self.assertEqual(report[0]["file"], "x/Band - Song.mp3")

    def test_library_override_applies_to_a_single_file(self):
        song = self.song("lib/x/Band - Song.mp3")
        (self.dir / "lib/overrides.json").write_text(json.dumps({"x/Band - Song.mp3": {"genre": "Mine"}}))
        os.environ["A2K_MUSIC_LIBRARY"] = str(self.dir / "lib")
        report, _ = self.tag(song)
        self.assertEqual(report[0]["metadata"]["genre"], "Mine")

    def test_split_artists(self):
        for text, expected in {"A": ["A"], "A feat. B": ["A", "B", "A feat. B"], "A (ft. B)": ["A", "B", "A (ft. B)"],
                               "AC/DC": ["AC/DC"], "Daft Punk": ["Daft Punk"],
                               "Earth, Wind & Fire": ["Earth", "Wind", "Fire", "Earth, Wind & Fire"]}.items():
            self.assertEqual(tag_music.split_artists(text), expected)


class Editing(Base):
    DOWN, ENTER, CLEAR = "\x1b[B", "\r", "\x05\x15"  # ctrl-e ctrl-u empties the line

    def edit(self, keys, *paths):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        out = io.StringIO()
        argv = ["tag_music.py", "--edit", *map(str, paths), "--backup-dir", str(self.dir / "backups")]
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()), \
                mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: True)), \
                contextlib.redirect_stdout(out):
            pipe.send_text(keys)
            tag_music.main()
        return out.getvalue()

    def test_change_remove_and_cover(self):
        cover = self.dir / "c.png"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=8x8", "-frames:v", "1",
                        str(cover)], check=True)
        for name in ("a.mp3", "a.opus"):
            song = self.song(name, title="Old", artist="Band", genre="Pop")
            original = song.read_bytes()
            keys = (self.ENTER + self.CLEAR + "New" + self.ENTER          # title
                    + self.DOWN * 4 + self.ENTER + self.CLEAR + self.ENTER  # remove genre
                    + self.DOWN * 4 + self.ENTER + str(cover) + self.ENTER  # cover
                    + self.DOWN + self.ENTER)                               # save
            self.assertIn("Saved", self.edit(keys, song))
            self.assertEqual(tag_music.read_tags(song)[0], {"title": "New", "artist": "Band", "artwork": True})
            self.assertEqual([b.read_bytes() for b in (self.dir / "backups").rglob(name)], [original])

    def test_cancel_and_bad_cover_change_nothing(self):
        song = self.song("a.opus", title="Old")
        before = song.read_bytes()
        out = self.edit(self.ENTER + "er" + self.ENTER + self.DOWN * 8 + self.ENTER + "/missing.png" + self.ENTER
                        + self.DOWN * 2 + self.ENTER, song)
        self.assertIn("Cannot use that cover", out)
        self.assertIn("Nothing changed", out)
        self.assertEqual(song.read_bytes(), before)

    def test_pick_from_folder_by_search(self):
        self.song("x/one.opus", title="One")
        two = self.song("x/two.opus", title="Two")
        self.edit("two" + self.ENTER + self.ENTER + "!" + self.ENTER + "\x1b[A" * 2 + self.ENTER + "\x03", self.dir / "x")
        self.assertEqual(tag_music.read_tags(two)[0]["title"], "Two!")


class Artwork(Base):
    def test_webp_named_png_is_converted(self):
        image = self.dir / "cover.png"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=16x16", "-frames:v", "1",
                        "-c:v", "libwebp", "-f", "webp", str(image)], check=True)
        self.assertEqual(image.read_bytes()[8:12], b"WEBP")
        data, mime = tag_music.load_artwork("cover.png", self.dir)
        self.assertEqual((data[:3], mime), (b"\xff\xd8\xff", "image/jpeg"))

    def test_not_an_image(self):
        (self.dir / "page.png").write_text("<html>")
        with self.assertRaisesRegex(ValueError, "not an image"):
            tag_music.load_artwork("page.png", self.dir)


class OneCommand(Base):
    def setUp(self):
        super().setUp()
        self.track = self.song("lib/Game/a.opus", title="T")
        os.environ["A2K_MUSIC_LIBRARY"] = str(self.dir / "lib")

    def test_tag_commands(self):
        with mock.patch.object(tag_music, "run") as run:
            a2kmt.main(["fill", "--apply", "Game/a.opus"])
            args = run.call_args.args[0]
            self.assertEqual((args.paths, args.apply, args.edit), ([self.track], True, False))
            a2kmt.main(["edit"])
            args = run.call_args.args[0]
            self.assertEqual((args.paths, args.apply, args.edit), ([], False, True))

    def test_fill_runs(self):
        found = mock.Mock(return_value=({"album": "Record"}, []))
        with mock.patch.object(tag_music, "lookup", found), contextlib.redirect_stdout(io.StringIO()):
            a2kmt.main(["fill", "--apply", "--library", str(self.dir / "lib"),
                      "--report", str(self.dir / "r.json"), "--backup-dir", str(self.dir / "b")])
        self.assertEqual(tag_music.read_tags(self.track)[0]["album"], "Record")

    def test_link_commands(self):
        with mock.patch.object(ytm_add, "replace_audio") as audio, mock.patch.object(ytm_add, "replace_cover") as cover, \
                mock.patch.object(ytm_add, "add_track") as add:
            a2kmt.main(["audio", "Game/a.opus", "https://x/"])
            audio.assert_called_with(self.track, "https://x/")
            a2kmt.main(["cover", "Game/a.opus"])
            cover.assert_called_with(self.track, None, None)
            a2kmt.main(["cover", "Game/a.opus", "c.png"])
            cover.assert_called_with(self.track, "c.png", None)
            a2kmt.main(["cover", "Game/a.opus", "https://x/"])
            cover.assert_called_with(self.track, None, "https://x/")
            a2kmt.main(["add", "https://x/", "-d", "Game"])
            self.assertEqual((add.call_args.args[0].url, add.call_args.args[0].dest), ("https://x/", "Game"))

    def test_add_needs_a_link(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            a2kmt.main(["add"])

    def test_alone_shows_examples(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            a2kmt.main([])
        self.assertIn('a2kmt audio song.opus "<link>"', out.getvalue())


class Retrying(unittest.TestCase):
    def download(self, *replies, **headers):
        """Run download against these status codes. Returns the result and the waits."""
        message = Message()
        for key, value in headers.items():
            message[key.replace("_", "-")] = value
        answers = [io.BytesIO(b"ok") if code == 200 else urllib.error.HTTPError("x", code, "", message, None)
                   for code in replies]
        with mock.patch("urllib.request.urlopen", side_effect=answers) as opened, \
                mock.patch("time.sleep") as sleep:
            try:
                result = tag_music.download("https://example.invalid/")
            except urllib.error.HTTPError as error:
                result = error.code
        self.assertEqual(opened.call_count, len(replies))
        return result, [call.args[0] for call in sleep.call_args_list]

    def test_busy_then_ok(self):
        self.assertEqual(self.download(503, 429, 200), (b"ok", [2, 4]))

    def test_gives_up(self):
        self.assertEqual(self.download(503, 503, 503, 503), (503, [2, 4, 8]))

    def test_other_errors_are_not_retried(self):
        self.assertEqual(self.download(404), (404, []))

    def test_retry_after_is_followed_up_to_a_limit(self):
        self.assertEqual(self.download(503, 200, Retry_After="10"), (b"ok", [10]))
        self.assertEqual(self.download(503, 200, Retry_After="9999"), (b"ok", [30]))


class Adding(Base):
    def test_destination(self):
        library = self.dir / "lib"
        self.assertEqual(ytm_add.destination("Game", library), library / "Game")
        self.assertEqual(ytm_add.destination("/else", library), Path("/else"))
        self.assertEqual(ytm_add.destination(None, library), Path.cwd())
        os.environ["A2K_MUSIC_STAGING"] = "/staging"
        self.assertEqual(ytm_add.destination(None, None), Path("/staging"))
        with self.assertRaises(SystemExit):
            ytm_add.destination("Game", None)

    def test_replace_finds_files_in_library(self):
        song = self.dir / "lib/Game/a.opus"
        song.parent.mkdir(parents=True)
        song.touch()
        self.assertEqual(ytm_add.find_target("Game/a.opus", self.dir / "lib"), song)
        with self.assertRaises(SystemExit):
            ytm_add.find_target("Game/b.opus", self.dir / "lib")

    def test_square_art_is_preferred_over_the_video_frame(self):
        art = self.dir / "art.png"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=32x32", "-frames:v", "1",
                        str(art)], check=True)
        info = {"thumbnails": [{"url": "https://x.example/small", "width": 16, "height": 16},
                               {"url": art.as_uri(), "width": 32, "height": 32},
                               {"url": "https://x.example/unknown"},
                               {"url": "https://x.example/frame", "width": 1280, "height": 720}]}
        with mock.patch.object(ytm_add, "run", side_effect=AssertionError("yt-dlp used")):
            thumb = ytm_add.download_thumbnail("https://x.example/", self.dir, info)
        self.assertEqual(thumb.read_bytes(), art.read_bytes())

    def test_video_frame_is_used_without_square_art(self):
        info = {"thumbnails": [{"url": "https://x.example/unknown"},
                               {"url": "https://x.example/frame", "width": 1280, "height": 720}]}
        for found in (info, {}):
            with mock.patch.object(ytm_add, "run") as run:
                thumb = ytm_add.download_thumbnail("https://x.example/", self.dir, found)
            self.assertIn("--write-thumbnail", run.call_args.args[0])
            self.assertEqual(thumb, self.dir / "thumb.jpg")

    def test_missing_programs_are_named(self):
        song = self.dir / "a.opus"
        song.touch()
        with mock.patch.object(ytm_add.shutil, "which", return_value=None):
            with self.assertRaisesRegex(SystemExit, "yt-dlp, ffmpeg, ffprobe, opustags"):
                a2kmt.main(["add", "https://x.example/"])
            with self.assertRaisesRegex(SystemExit, "yt-dlp, ffmpeg, ffprobe, opustags"):
                a2kmt.main(["audio", str(song), "https://x.example/"])
            with self.assertRaisesRegex(SystemExit, "installed: ffmpeg, ffprobe, opustags\\."):
                a2kmt.main(["cover", str(song), "image.png"])

    def test_missing_python_package_is_named(self):
        with mock.patch.dict(sys.modules, {"tag_music": None}), \
                self.assertRaisesRegex(SystemExit, "not installed: tag_music"):
            a2kmt.main(["fill", str(self.dir)])

    @unittest.skipUnless(shutil.which("opustags"), "needs opustags")
    def test_replace_audio_keeps_tags(self):
        song = self.song("lib/a.opus", title="日本語", artist="Band", REPLAYGAIN_TRACK_GAIN="-3 dB")
        tagged = tag_music.OggOpus(song)
        tagged["comment"], tagged["description"] = "https://old.example/", "one\ntwo"
        tagged.save()
        original = song.read_bytes()
        fresh = self.song("new.opus", title="Wrong", album="Wrong")
        info = {"id": "abc", "extractor_key": "Youtube"}
        out = io.StringIO()
        with mock.patch.object(ytm_add, "video_info", return_value=info), \
                mock.patch.object(ytm_add, "download_audio", return_value=fresh), \
                mock.patch.object(ytm_add, "need"), \
                mock.patch.object(ytm_add, "DATA_DIR", self.dir / "data"), contextlib.redirect_stdout(out):
            ytm_add.replace_audio(song, "https://x.example/")
        tags = {k: v for k, v in tag_music.OggOpus(song).items() if k != "encoder"}
        self.assertEqual(tags, {"title": ["日本語"], "artist": ["Band"], "description": ["one\ntwo"],
                                "comment": ["https://music.youtube.com/watch?v=abc"]})
        self.assertEqual(tag_music.audio_hash(song), tag_music.audio_hash(fresh))
        self.assertEqual([b.read_bytes() for b in (self.dir / "data").rglob("a.opus")], [original])
        self.assertEqual([p.name for p in song.parent.iterdir()], ["a.opus"])


if __name__ == "__main__":
    unittest.main()
