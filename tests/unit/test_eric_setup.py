"""
tests/unit/test_eric_setup.py
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Mock-based tests for ``finamt setup-eric`` (no real ERiC needed).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from finamt.eric import constants, locate, notices, setup
from finamt.tax.eric_wrapper import parse_version_xml


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Redirect ERiC install root and eric.json into a temp dir."""
    monkeypatch.setattr(locate, "INSTALL_ROOT", tmp_path / "eric")
    monkeypatch.setattr(locate, "CONFIG_PATH", tmp_path / "eric.json")
    return tmp_path


def _make_zip(path: Path, lib_name: str | None = None, plugins: bool = True) -> Path:
    lib_name = lib_name or locate.lib_filename()
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"ERiC-43.4.6.0/Platform/lib/{lib_name}", b"fake")
        if plugins:
            z.writestr("ERiC-43.4.6.0/Platform/lib/plugins/libcheckUStVA.so", b"fake")
    return path


def _confirm(answer: bool):
    return (
        patch.object(notices, "ask", return_value=answer),
        patch.object(notices, "_page"),
    )


def _run(package: Path, answer: bool = True) -> int:
    ask, page = _confirm(answer)
    with ask, page:
        return setup.run_setup(package=package)


class TestSafeExtract:
    @pytest.mark.parametrize("name", ["../evil.txt", "/abs/evil.txt", "a/../../evil.txt"])
    def test_rejects_zip_slip(self, tmp_path, name):
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(name, b"x")
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(archive) as z, pytest.raises(ValueError):
            setup.safe_extract(z, dest)
        assert not (tmp_path / "evil.txt").exists()

    def test_extracts_normal_archive(self, tmp_path):
        archive = _make_zip(tmp_path / "ok.zip")
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(archive) as z:
            setup.safe_extract(z, dest)
        assert locate.find_lib_dir(dest) is not None


class TestRunSetup:
    def test_declined_notice_extracts_nothing(self, home):
        pkg = _make_zip(home / "ERiC-43.4.6.0-test.jar")
        assert _run(pkg, answer=False) == setup.EXIT_DECLINED
        assert not locate.INSTALL_ROOT.exists()
        assert not locate.CONFIG_PATH.exists()

    def test_non_zip_rejected(self, home):
        pkg = home / "ERiC-1.0.jar"
        pkg.write_text("not a zip")
        assert _run(pkg) == setup.EXIT_INVALID_PACKAGE

    def test_wrong_platform(self, home):
        other = next(n for n in locate.ALL_LIB_NAMES if n != locate.lib_filename())
        pkg = _make_zip(home / "ERiC-43.4.6.0-test.jar", lib_name=other)
        assert _run(pkg) == setup.EXIT_PLATFORM
        assert not locate.CONFIG_PATH.exists()

    def test_missing_plugins_folder(self, home):
        pkg = _make_zip(home / "ERiC-43.4.6.0-test.jar", plugins=False)
        assert _run(pkg) == setup.EXIT_INVALID_PACKAGE

    def test_too_old_version_removed(self, home, monkeypatch):
        monkeypatch.setattr(constants, "MIN_ERIC_VERSION", "99.0.0.0")
        pkg = _make_zip(home / "ERiC-43.4.6.0-test.jar")
        with patch.object(locate, "read_version", return_value="43.4.6.0"):
            assert _run(pkg) == setup.EXIT_TOO_OLD
        assert not (locate.INSTALL_ROOT / "43.4.6.0").exists()
        assert not locate.CONFIG_PATH.exists()

    def test_success_writes_record(self, home):
        pkg = _make_zip(home / "ERiC-43.4.6.0-test.jar")
        with patch.object(locate, "read_version", return_value="43.4.6.0"):
            assert _run(pkg) == setup.EXIT_OK
        record = locate.load_record()
        assert record["eric_version"] == "43.4.6.0"
        assert record["notices_version"] == constants.NOTICES_VERSION
        assert (Path(record["eric_dir"]) / "plugins").is_dir()
        assert locate.stored_eric_home() == record["eric_dir"]

    def test_existing_folder_is_registered_without_copy(self, home):
        lib = home / "ERiC-43.4.6.0" / "lib"
        (lib / "plugins").mkdir(parents=True)
        (lib / locate.lib_filename()).write_bytes(b"fake")
        ask, page = _confirm(True)
        with ask, page, patch.object(locate, "read_version", return_value="43.4.6.0"):
            assert setup.run_setup(eric_dir=home / "ERiC-43.4.6.0") == setup.EXIT_OK
        assert locate.load_record()["eric_dir"] == str(lib)
        assert not locate.INSTALL_ROOT.exists()


class TestGate:
    def test_blocked_without_confirmation(self, home):
        assert "finamt setup-eric" in (locate.check_ready(home) or "")

    def test_blocked_when_notices_version_changed(self, home, monkeypatch):
        locate.save_record({"notices_confirmed_at": "x", "notices_version": "1999-01-01"})
        assert locate.check_ready(home) is not None

    def test_ready_after_confirmation(self, home):
        locate.save_record(notices.confirmation_record())
        assert locate.check_ready(home) is None

    def test_blocked_when_version_too_old(self, home, monkeypatch):
        monkeypatch.setattr(constants, "MIN_ERIC_VERSION", "44.0.0.0")
        locate.save_record(
            {**notices.confirmation_record(), "eric_dir": str(home), "eric_version": "43.4.6.0"}
        )
        assert "older" in (locate.check_ready(home) or "")


class TestVersionHelpers:
    def test_parse_version_xml(self):
        xml = (
            "<EricVersion><Bibliothek><Name>ericapi.dll</Name>"
            "<Produktversion>43, 4, 6, 0</Produktversion></Bibliothek></EricVersion>"
        )
        assert parse_version_xml(xml) == "43.4.6.0"

    def test_parse_version_xml_missing(self):
        with pytest.raises(ValueError):
            parse_version_xml("<EricVersion/>")

    def test_is_older(self):
        assert locate.is_older("43.4.6.0", "43.10.0.0")
        assert not locate.is_older("44.1.6.0", "43.4.6.0")

    def test_version_from_path(self):
        assert locate.version_from_path("/x/ERiC-43.4.6.0/Darwin-universal/lib") == "43.4.6.0"
        assert locate.version_from_path("/x/lib") is None


class TestNoticesAndDefaults:
    def test_notice_texts_are_bundled(self):
        assert "Datenschutzhinweis" in notices.load_text("datenschutzhinweis_de.txt")
        assert "Anhang 2" in notices.load_text("anhang2_datenschutz_de.txt")

    def test_default_hersteller_id(self):
        assert constants.HERSTELLER_ID == "40024"

    def test_ask_requires_explicit_yes(self):
        with patch("click.prompt", return_value="maybe"):
            assert notices.ask("ok?") is False
        with patch("click.prompt", return_value="yes"):
            assert notices.ask("ok?") is True
