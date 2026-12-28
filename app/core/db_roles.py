"""Names of the two database roles the deployed stack connects as.

``OWNER_ROLE`` owns every schema object; only migrations and the provisioning
worker use it. ``APP_ROLE`` is what the api, worker and beat run as: no
superuser, no ownership, DML only — so it cannot disable the ledger
append-only triggers. ``scripts/setup_db_roles.py`` creates and grants both.
"""
from __future__ import annotations

from typing import Final

OWNER_ROLE: Final = "sacco_owner"
APP_ROLE: Final = "sacco_app"
