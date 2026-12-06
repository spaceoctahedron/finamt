"""``finamt setup-eric``: register a user-downloaded ERiC package."""

from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import click

from finamt.eric import constants, locate, notices

EXIT_OK = 0
EXIT_DECLINED = 1
EXIT_INVALID_PACKAGE = 2
EXIT_TOO_OLD = 3
EXIT_PLATFORM = 4

_INTRO = """\
ERiC is the official ELSTER library finamt uses to submit returns to the Finanzamt.
It is NOT included in finamt (the license does not allow redistribution).

  1. Request developer access at https://www.elster.de/eportal/softwareentwickler
  2. Download the ERiC package for your platform (ERiC-<version>-<platform>.jar).
  3. Pass it to this command, or pass an already unpacked ERiC folder.
"""


def safe_extract(archive: zipfile.ZipFile, dest: Path) -> None:
    """Extract *archive* into *dest*, rejecting entries that would escape it (zip-slip)."""
    root = dest.resolve()
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or (parts and parts[0].endswith(":")):
            raise ValueError(f"Unsafe path in archive: {info.filename!r}")
        target = (root / name).resolve()
        if root != target and root not in target.parents:
            raise ValueError(f"Unsafe path in archive: {info.filename!r}")
    archive.extractall(root)


def _fail(message: str, code: int) -> int:
    click.echo(f"\nError: {message}", err=True)
    return code


def _register(lib_dir: Path, version: str) -> int:
    """Write eric.json and print the success message."""
    record = locate.load_record()
    record.update(
        {
            "eric_dir": str(lib_dir),
            "eric_version": version,
            **notices.confirmation_record(),
        }
    )
    locate.save_record(record)

    click.echo(f"\nERiC {version} is ready.")
    click.echo(f"  Library folder: {lib_dir}")
    click.echo(f"  Config:         {locate.CONFIG_PATH}")
    click.echo("\nNext: start `finamt serve` and submit from the tax return panels.")
    click.echo("Certificate and PIN stay on your machine and are only used when you submit.")
    return EXIT_OK


def _check_lib_dir(lib_dir: Path) -> tuple[str, int] | None:
    if not (lib_dir / "plugins").is_dir():
        return (
            f"No 'plugins' folder next to the ERiC library in {lib_dir}. "
            "Keep the folder structure of the ERiC package intact.",
            EXIT_INVALID_PACKAGE,
        )
    return None


def _verify_version(lib_dir: Path) -> tuple[str | None, str | None, int]:
    """Load ERiC and return (version, error message, exit code)."""
    try:
        version = locate.read_version(lib_dir)
    except OSError as exc:
        return None, f"ERiC could not be loaded on this system ({exc}).", EXIT_PLATFORM
    except Exception as exc:  # EricError etc.
        return None, f"ERiC could not be initialised: {exc}", EXIT_INVALID_PACKAGE
    minimum = constants.MIN_ERIC_VERSION
    if minimum and locate.is_older(version, minimum):
        return (
            version,
            f"ERiC {version} is older than the required minimum {minimum}. "
            "Download the current ERiC from elster.de.",
            EXIT_TOO_OLD,
        )
    return version, None, EXIT_OK


def _setup_from_folder(folder: Path) -> int:
    lib_dir = locate.find_lib_dir(folder)
    if lib_dir is None:
        others = locate.find_lib_dir(folder, locate.ALL_LIB_NAMES)
        if others is not None:
            return _fail(
                f"This ERiC is built for another platform (this system needs "
                f"{locate.lib_filename()}).",
                EXIT_PLATFORM,
            )
        return _fail(f"{locate.lib_filename()} not found in {folder}.", EXIT_INVALID_PACKAGE)
    problem = _check_lib_dir(lib_dir)
    if problem:
        return _fail(*problem)
    version, error, code = _verify_version(lib_dir)
    if error:
        return _fail(error, code)
    return _register(lib_dir, version or "unknown")


def _setup_from_package(package: Path) -> int:
    locate.INSTALL_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=locate.INSTALL_ROOT, prefix=".unpack-"))
    final: Path | None = None
    try:
        try:
            with zipfile.ZipFile(package) as archive:
                safe_extract(archive, tmp)
        except ValueError as exc:
            return _fail(str(exc), EXIT_INVALID_PACKAGE)

        lib_dir = locate.find_lib_dir(tmp)
        if lib_dir is None:
            others = locate.find_lib_dir(tmp, locate.ALL_LIB_NAMES)
            if others is not None:
                return _fail(
                    f"This ERiC package is built for another platform (this system needs "
                    f"{locate.lib_filename()}).",
                    EXIT_PLATFORM,
                )
            return _fail(
                f"{locate.lib_filename()} not found in the package.", EXIT_INVALID_PACKAGE
            )
        problem = _check_lib_dir(lib_dir)
        if problem:
            return _fail(*problem)

        name = locate.version_from_path(package.name) or locate.version_from_path(lib_dir)
        final = locate.INSTALL_ROOT / (name or package.stem)
        if final.exists():
            shutil.rmtree(final)
        rel = lib_dir.relative_to(tmp)
        shutil.move(str(tmp), str(final))
        lib_dir = final / rel

        version, error, code = _verify_version(lib_dir)
        if error:
            shutil.rmtree(final, ignore_errors=True)
            return _fail(error, code)
        return _register(lib_dir, version or name or "unknown")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_setup(package: Path | None = None, eric_dir: Path | None = None) -> int:
    """Run the interactive setup. Returns the process exit code."""
    click.echo(_INTRO)

    if package is None and eric_dir is None:
        answer = click.prompt("Path to the ERiC package (.jar/.zip) or an unpacked ERiC folder")
        path = Path(answer).expanduser()
        package, eric_dir = (None, path) if path.is_dir() else (path, None)

    package = package.expanduser() if package else None
    eric_dir = eric_dir.expanduser() if eric_dir else None

    # Cheap checks first, so nobody reads the notices for a wrong file.
    if package is not None:
        if not package.is_file() or not zipfile.is_zipfile(package):
            return _fail(
                f"{package} is not a valid ERiC package (expected the .jar/.zip from elster.de).",
                EXIT_INVALID_PACKAGE,
            )
    elif eric_dir is None or not eric_dir.is_dir():
        return _fail(f"{eric_dir} is not a folder.", EXIT_INVALID_PACKAGE)

    if not notices.show_and_confirm():
        click.echo("\nNotices not confirmed. Nothing was installed.")
        return EXIT_DECLINED

    if package is not None:
        return _setup_from_package(package)
    return _setup_from_folder(eric_dir)  # type: ignore[arg-type]
