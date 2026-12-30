"""Read optional user settings outside the source tree."""

from pathlib import Path


def config(section):
    import tomllib

    path = Path.home() / ".config/pima-tools/config.toml"
    if not path.exists():
        return {}
    with path.open("rb") as src:
        return tomllib.load(src).get(section, {})


def use_local_venv():
    """Use the local virtual environment when run as a script."""
    import os
    import sys

    env = Path(__file__).resolve().parent / ".venv"
    python = env / "bin" / "python"
    if python.is_file() and Path(sys.prefix).resolve() != env.resolve():
        os.execv(python, [str(python), *sys.argv])
