"""Locate, verify and record the user's local ERiC installation."""

from __future__ import annotations

import json
import platform
import re
from pathlib import Path

from finamt.eric import constants
from finamt.storage.project import FINAMT_HOME

# ERiC unpacked by ``finamt setup-eric --package`` lives here, one folder per version.
INSTALL_ROOT = FINAMT_HOME / "eric"
# Records which ERiC folder to use and that the user confirmed the notices.
CONFIG_PATH = FINAMT_HOME / "eric.json"

ALL_LIB_NAMES = ("ericapi.dll", "libericapi.so", "libericapi.dylib")


def lib_filename() -> str:
    """Name of the ERiC API library for the current OS."""
    system = platform.system()
    if system == "Windows":
        return "ericapi.dll"
    if system == "Darwin":
        return "libericapi.dylib"
    return "libericapi.so"


# ---------------------------------------------------------------------------
# eric.json
# ---------------------------------------------------------------------------


def load_record() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_record(record: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(record, indent=2), encoding="utf-8")


def stored_eric_home() -> str | None:
    """ERiC lib folder recorded by ``finamt setup-eric`` (if it still exists)."""
    path = load_record().get("eric_dir")
    return path if path and Path(path).is_dir() else None


# ---------------------------------------------------------------------------
# Layout and versions
# ---------------------------------------------------------------------------


def find_lib_dir(root: Path, names: tuple[str, ...] | None = None) -> Path | None:
    """Return the folder holding the ERiC library (shallowest match under *root*)."""
    names = names or (lib_filename(),)
    hits = [p for n in names for p in root.rglob(n) if p.is_file()]
    if not hits:
        return None
    return min(hits, key=lambda p: len(p.parts)).parent


def version_from_path(path: str | Path) -> str | None:
    """Extract ``43.4.6.0`` from a path like ``.../ERiC-43.4.6.0/...``."""
    m = re.search(r"ERiC-(\d+\.\d+\.\d+(?:\.\d+)?)", str(path), flags=re.IGNORECASE)
    return m.group(1) if m else None


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version))


def is_older(version: str, minimum: str) -> bool:
    return version_key(version) < version_key(minimum)


def read_version(lib_dir: str | Path) -> str:
    """Load ERiC from *lib_dir* and return its version (calls ``EricVersion``)."""
    from finamt.tax.eric_wrapper import EricSession

    with EricSession(str(lib_dir)) as eric:
        return eric.version()


# ---------------------------------------------------------------------------
# Gate used before every submission
# ---------------------------------------------------------------------------


def check_ready(eric_home: str | Path) -> str | None:
    """Return a problem description when submission must be blocked, else None."""
    record = load_record()
    if not record.get("notices_confirmed_at") or (
        record.get("notices_version") != constants.NOTICES_VERSION
    ):
        return (
            "The ERiC data protection notices have not been confirmed. "
            "Run `finamt setup-eric` once (it asks you to read and confirm them)."
        )

    minimum = constants.MIN_ERIC_VERSION
    if minimum:
        recorded = record.get("eric_dir")
        same = recorded and Path(recorded).resolve() == Path(eric_home).resolve()
        installed = record.get("eric_version") if same else version_from_path(eric_home)
        if installed and is_older(installed, minimum):
            return (
                f"Installed ERiC {installed} is older than the required minimum {minimum}. "
                "Download the current ERiC from elster.de and run `finamt setup-eric` again."
            )
    return None
