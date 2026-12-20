# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PlatformStore — control-plane SQLite (WAL + a single serialized writer).

Portable SQL (later migration to Postgres without a rewrite — plan §5). Every
write goes through `write_lock`; reads take advantage of WAL without a lock.

The class is assembled from one mixin per aggregate in ``db_parts/`` (accounts,
devices, usage, satellite_ops, credentials, skills, models, settings,
offboarding, dashboards, providers, routing); connection mechanics live in
``db_parts._base`` and DDL + migrations in ``db_parts.schema``. This module
stays the single public import point (``from .db import PlatformStore``).
"""

from __future__ import annotations

from pathlib import Path

from .db_parts._base import StoreBase
from .db_parts.accounts import AccountsMixin
from .db_parts.credentials import CredentialsMixin
from .db_parts.dashboards import DashboardsMixin
from .db_parts.devices import DevicesMixin
from .db_parts.inbox import InboxMixin
from .db_parts.models import ModelsMixin
from .db_parts.offboarding import OffboardingMixin
from .db_parts.providers import ProvidersMixin
from .db_parts.routing import ROUTING_RETENTION_DAYS, RoutingMixin
from .db_parts.satellite_ops import SatelliteOpsMixin
from .db_parts.schema import SCHEMA as _SCHEMA
from .db_parts.schema import apply_schema
from .db_parts.settings import SettingsMixin
from .db_parts.shared_folders import SharedFoldersMixin
from .db_parts.shared_skills import SharedSkillsMixin
from .db_parts.skills import SkillsMixin
from .db_parts.usage import USAGE_SESSION, USAGE_STRATEGY, USAGE_UPSTREAM, UsageMixin

__all__ = [
    "ROUTING_RETENTION_DAYS",
    "USAGE_SESSION",
    "USAGE_STRATEGY",
    "USAGE_UPSTREAM",
    "PlatformStore",
    "_SCHEMA",
]


class PlatformStore(
    AccountsMixin,
    DevicesMixin,
    UsageMixin,
    SatelliteOpsMixin,
    CredentialsMixin,
    SkillsMixin,
    ModelsMixin,
    SettingsMixin,
    OffboardingMixin,
    SharedFoldersMixin,
    SharedSkillsMixin,
    InboxMixin,
    DashboardsMixin,
    ProvidersMixin,
    RoutingMixin,
    StoreBase,
):
    def __init__(self, db_path: Path) -> None:
        self._init_connection_state(db_path)
        with self.write_lock:
            apply_schema(self)
