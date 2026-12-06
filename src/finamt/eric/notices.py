"""Notice texts the ERiC license requires finamt to show before first use."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import click

from finamt.eric import constants

_DATA = Path(__file__).parent / "data"

LOG_NOTICE = """\
ERiC log files / ERiC-Protokolldateien

EN: ERiC writes log files locally on this computer (in the eric_logs folder of
    your finamt project). They stay on your machine. They are only passed to
    anyone, for example for support, with your explicit permission.
DE: ERiC schreibt Protokolldateien lokal auf diesen Rechner (im Ordner
    eric_logs Ihres finamt-Projekts). Sie verbleiben auf Ihrem Rechner und
    werden nur mit Ihrer ausdruecklichen Erlaubnis weitergegeben, z. B. fuer
    Supportzwecke.
"""

BACKUP_NOTICE = """\
Backups / Datensicherung

EN: Back up your data regularly. finamt and ERiC do not replace backups.
DE: Sichern Sie Ihre Daten regelmaessig. finamt und ERiC ersetzen keine
    Datensicherung.
"""


def load_text(name: str) -> str:
    return (_DATA / name).read_text(encoding="utf-8")


def ask(prompt: str) -> bool:
    """Explicit confirmation: the user has to type yes / ja."""
    answer = click.prompt(f"{prompt} (type 'yes' to confirm)", default="", show_default=False)
    return answer.strip().lower() in {"yes", "y", "ja", "j"}


def _page(text: str) -> None:
    click.echo_via_pager(text)


def show_and_confirm() -> bool:
    """Show all notices in order. Returns False as soon as one is declined."""
    click.echo("\n" + load_text("datenschutzhinweis_de.txt"))
    if not ask("I have read the data protection notice above"):
        return False

    click.echo("\nNext: the full data protection information of the tax administration.")
    _page(load_text("anhang2_datenschutz_de.txt"))
    if not ask("I have read the data protection information (Anhang 2)"):
        return False

    click.echo("\n" + LOG_NOTICE)
    if not ask("I have read the log file notice"):
        return False

    click.echo("\n" + BACKUP_NOTICE)
    return ask("I have read the backup notice")


def confirmation_record() -> dict:
    return {
        "notices_confirmed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notices_version": constants.NOTICES_VERSION,
    }
