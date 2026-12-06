"""Constants for the ERiC integration."""

from __future__ import annotations

# Hersteller-ID (product number) registered for finamt by Space Octahedron GmbH.
# FORKS MUST REGISTER THEIR OWN ID. Do not reuse this value.
# It is only the default: FINAMT_ELSTER_HERSTELLER_ID or the UI value override it.
HERSTELLER_ID = "40024"

# Minimum ERiC version required by the tax administration ("Mindestversion"),
# e.g. "43.4.6.0". Raise it whenever the minimum is raised (see the ERiC release
# notes). None = not enforced yet.
MIN_ERIC_VERSION: str | None = None

# "Stand" date of the bundled notice texts (Anhang 2). Bump it when the texts in
# ``data/`` change; users must then confirm them again.
NOTICES_VERSION = "2021-07-01"
