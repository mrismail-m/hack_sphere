"""Authority hierarchy, dynamic role registry, and conflict resolution."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.constraints import AREA_NAMES, AUTHORITY_LEVELS
from app.validation.conflict import parse_date
from app.validation.schema import Fact, Message

logger = logging.getLogger(__name__)


@dataclass
class RoleDefinition:
    """Role entry controlling update permissions across operational areas."""

    name: str
    authority_level: int = 5
    allowed_areas: list[str] = field(default_factory=lambda: sorted(AREA_NAMES))
    can_modify_funds: bool = False
    is_custom: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "authority_level": self.authority_level,
            "allowed_areas": self.allowed_areas,
            "can_modify_funds": self.can_modify_funds,
            "is_custom": self.is_custom,
        }


class RoleRegistry:
    """Registry of built-in and user-created sender roles."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._roles: dict[str, RoleDefinition] = {}
        self._seed_defaults()
        if path and path.exists():
            self._load(path)

    def _seed_defaults(self) -> None:
        default_areas = {
            "official": sorted(AREA_NAMES),
            "ngo": sorted(AREA_NAMES),
            "finance": ["budget", "food", "medical", "shelter", "transport"],
            "donor": ["budget", "food", "medical", "shelter", "transport"],
            "supplier": ["food", "medical", "budget"],
            "transport": ["transport", "medical", "budget"],
            "driver": ["transport", "medical"],
            "medical": ["medical", "transport", "shifts"],
            "volunteer": ["shifts"],
            "village": ["shelter", "food"],
            "unknown": sorted(AREA_NAMES),
            "media": [],
        }
        for name, level in AUTHORITY_LEVELS.items():
            self._roles[name] = RoleDefinition(
                name=name,
                authority_level=level,
                allowed_areas=default_areas.get(name, sorted(AREA_NAMES)),
                can_modify_funds=name in {"official", "ngo", "finance", "donor"},
                is_custom=False,
            )

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for item in raw:
                key = item["name"].strip().lower()
                self._roles[key] = RoleDefinition(
                    name=item["name"],
                    authority_level=int(item.get("authority_level", 5)),
                    allowed_areas=list(item.get("allowed_areas", sorted(AREA_NAMES))),
                    can_modify_funds=bool(item.get("can_modify_funds", False)),
                    is_custom=bool(item.get("is_custom", True)),
                )
        except Exception as exc:
            logger.warning("Failed to load roles from %s: %s", path, exc)

    def save(self) -> None:
        if not self.path:
            return
        custom = [r.to_dict() for r in self._roles.values() if r.is_custom]
        self.path.write_text(json.dumps(custom, indent=2), encoding="utf-8")

    def list_roles(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self._roles.values()]

    def get(self, name: str) -> RoleDefinition | None:
        return self._roles.get(name.strip().lower())

    def add_role(
        self,
        name: str,
        allowed_areas: list[str] | None = None,
        authority_level: int = 6,
        can_modify_funds: bool = False,
    ) -> RoleDefinition:
        """Register a new custom role (e.g., from the UI Role Selector)."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Role name cannot be empty")
        areas = (
            sorted(AREA_NAMES)
            if not allowed_areas or "all" in [a.lower() for a in allowed_areas]
            else [a.lower() for a in allowed_areas if a.lower() in AREA_NAMES]
        )
        role = RoleDefinition(
            name=clean_name,
            authority_level=max(1, min(10, int(authority_level))),
            allowed_areas=areas,
            can_modify_funds=can_modify_funds or ("budget" in areas),
            is_custom=True,
        )
        self._roles[clean_name.lower()] = role
        self.save()
        return role

    def authority_for(self, category: str) -> int:
        role = self.get(category)
        if role:
            return role.authority_level
        return AUTHORITY_LEVELS.get(category.strip().lower(), 1)


def check_authority(
    message: Message,
    role_registry: RoleRegistry | None = None,
    selected_role: str | None = None,
) -> tuple[bool, str | None]:
    """Verify sender/selected role has authority to apply the message's changes."""
    category = (selected_role or message.sender_category).strip().lower()

    if category == "media":
        return False, "Media messages are informational only"

    if role_registry is not None:
        role_def = role_registry.get(category)
        if role_def is None and selected_role:
            return False, f"Unregistered role: {selected_role}"
        if role_def is not None and role_def.is_custom:
            disallowed = [
                area for area in message.affected_areas if area not in role_def.allowed_areas
            ]
            if disallowed:
                return (
                    False,
                    f"Role '{role_def.name}' is not permitted to update area(s): {', '.join(disallowed)}",
                )
            return True, None

    if category == "unknown":
        for constraint in message.constraints:
            if constraint.subject in {"fund", "policy"}:
                return False, "Unknown sender cannot modify funds or policy rules"
        logger.warning("Message %s from unknown sender - facts accepted with flag", message.id)
        return True, None

    return True, None


def resolve_conflict(
    fact_a: Fact,
    fact_b: Fact,
    msg_a: Message,
    msg_b: Message,
    role_registry: RoleRegistry | None = None,
) -> Fact:
    """Resolve conflicting facts by higher authority level, then more recent date."""
    auth_a = (
        role_registry.authority_for(msg_a.sender_category)
        if role_registry
        else AUTHORITY_LEVELS.get(msg_a.sender_category, 1)
    )
    auth_b = (
        role_registry.authority_for(msg_b.sender_category)
        if role_registry
        else AUTHORITY_LEVELS.get(msg_b.sender_category, 1)
    )

    if auth_a > auth_b:
        logger.info("Conflict resolved by authority (%s > %s): msg #%s wins", auth_a, auth_b, msg_a.id)
        return fact_a
    if auth_b > auth_a:
        logger.info("Conflict resolved by authority (%s > %s): msg #%s wins", auth_b, auth_a, msg_b.id)
        return fact_b

    date_a = parse_date(msg_a.date) if msg_a.date else parse_date("1970-01-01")
    date_b = parse_date(msg_b.date) if msg_b.date else parse_date("1970-01-01")

    if date_a > date_b:
        logger.info("Conflict resolved by recency (%s > %s): msg #%s wins", date_a.date(), date_b.date(), msg_a.id)
        return fact_a
    if date_b > date_a:
        logger.info("Conflict resolved by recency (%s > %s): msg #%s wins", date_b.date(), date_a.date(), msg_b.id)
        return fact_b

    raise ValueError(
        f"Cannot resolve conflict: messages {msg_a.id} and {msg_b.id} have equal authority and timestamps"
    )
