"""
finamt.tax
~~~~~~~~~~~~~
Tax return computation modules.

Currently implemented:
  - ``UStVA``  — Umsatzsteuer-Voranmeldung (VAT pre-return)
  - ``USt``    — Umsatzsteuerjahreserklärung (E50, annual VAT return)
  - ``KSt``    — Körperschaftsteuererklärung (E30, corporate income tax)
  - ``EÜR``    — Einnahmen-Überschuss-Rechnung (Anlage EÜR, § 4 Abs. 3 EStG)

Planned:
  - ``GewSt``     — Gewerbesteuer
  - ``JA``        — Jahresabschluss
  - ``anlage_n``  — Anlage N (employment income)
"""

from .eur import EURReport, generate_eur
from .kst import KStReport, generate_kst
from .ustva import USTVALineItem, USTVAReport, generate_ustva

__all__ = [
    "EURReport",
    "generate_eur",
    "USTVAReport",
    "USTVALineItem",
    "generate_ustva",
    "KStReport",
    "generate_kst",
]
