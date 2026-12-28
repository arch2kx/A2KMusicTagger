"""Where the library lives. Shared by tag_music.py and ytm_add.py."""
import os
import sys
import tomllib
from pathlib import Path

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "a2kmusictagger/config.toml"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "tag-music"


def absolute(path):
    """Expand ~ and make absolute, without resolving symlinks."""
    return Path(os.path.abspath(Path(path).expanduser()))


def setting(name, option=None):
    """A folder from the command line, then A2K_MUSIC_<NAME>, then the config file, or None."""
    value = option or os.environ.get(f"A2K_MUSIC_{name.upper()}")
    if not value and CONFIG.is_file():
        try:
            value = tomllib.loads(CONFIG.read_text(encoding="utf-8")).get(name)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            sys.exit(f"Bad config file {CONFIG}: {error}")
        if value and not isinstance(value, str):
            sys.exit(f"Bad config file {CONFIG}: {name} must be a quoted path")
    return absolute(value) if value else None


def library_help():
    return f"music library folder (default: $A2K_MUSIC_LIBRARY, then library in {CONFIG})"
