"""Staff system core (Phase 5, README §8a).

5.1 is a genuine upgrade over both references -- ZHA's flat
`developer`/`hidden` booleans become roles with permission flags plus
per-user overrides. The parts that don't need Postgres live here:

- `Permission` flags and the role catalog (`content/staff_roles.json`,
  loader-validated, seeded into the DB at startup);
- `StaffProfile`, the per-connection cache -- effective permission set =
  the role's flags plus granted overrides minus revoked ones, resolved
  once at login so a mid-fight permission check never touches the DB;
- escalation safety: a staff action may only target players at a
  strictly lower level (a moderator can't mute an admin), and unknown
  permission strings are a content error, not silent no-ops.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PERMISSIONS: frozenset[str] = frozenset(
    {
        "kick",
        "mute",
        "warn",
        "freeze",
        "spectate",
        "reports_view",
        "ban",
        "temp_ban",
        "teleport",
        "invisible",
        "staff_chat",
        "appeals_review",
        "roles_manage",
        "server_update",
        "content_publish",
        "broadcast",
    }
)


@dataclass(frozen=True, slots=True)
class RoleDef:
    id: str
    name: str
    level: int
    permissions: frozenset[str]


@dataclass(frozen=True, slots=True)
class RolesConfig:
    roles: dict[str, RoleDef]

    def role_for_level(self, level: int) -> RoleDef | None:
        for role in self.roles.values():
            if role.level == level:
                return role
        return None

    def as_tuples(self) -> list[tuple[str, str, int, list[str]]]:
        """(id, name, level, permissions) tuples for StaffRepo.seed_roles,
        in catalog order."""
        return [
            (role.id, role.name, role.level, sorted(role.permissions))
            for role in self.roles.values()
        ]


@dataclass
class StaffProfile:
    """One connected player's effective staff standing. Everyone has one
    (a plain player's is empty at level 0) so checks never branch on
    "is this a staff member" -- they ask "does this profile have the
    flag"."""

    player_id: str
    role_id: str = "player"
    role_name: str = "Player"
    level: int = 0
    permissions: frozenset[str] = field(default_factory=frozenset)

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    def outranks(self, other: StaffProfile) -> bool:
        """Strictly higher level required to act on someone -- equal
        levels can't moderate each other, which makes a stolen moderator
        account unable to silence the moderators who'd catch it."""
        return self.level > other.level


def effective_permissions(
    role: RoleDef, grants: set[str], revocations: set[str]
) -> frozenset[str]:
    """Role flags + per-user grants - per-user revocations. A revocation
    of a flag the role never had is allowed (harmless, and simpler than
    rejecting)."""
    return (set(role.permissions) | grants) - revocations


def role_from_json(data: object) -> tuple[RolesConfig, list[str]]:
    """Parse/validate content/staff_roles.json. Unknown permission flags
    are errors (a typo'd "teleprot" must not silently grant nothing)."""
    where = "staff_roles.json"
    if not isinstance(data, dict) or not isinstance(data.get("roles"), list):
        return RolesConfig(roles={}), [f"{where}: expected an object with a roles list"]
    errors: list[str] = []
    roles: dict[str, RoleDef] = {}
    seen_names: set[str] = set()
    seen_levels: set[int] = set()
    for index, spec in enumerate(data["roles"]):
        label = f"{where}: role[{index}]"
        if not isinstance(spec, dict):
            errors.append(f"{label} must be an object")
            continue
        role_id = spec.get("id")
        name = spec.get("name")
        level = spec.get("level")
        permissions = spec.get("permissions", [])
        if not isinstance(role_id, str) or not role_id:
            errors.append(f"{label}: 'id' must be a non-empty string")
        elif role_id in roles:
            errors.append(f"{where}: duplicate role id '{role_id}'")
        if not isinstance(name, str) or not name:
            errors.append(f"{label}: 'name' must be a non-empty string")
        elif name in seen_names:
            errors.append(f"{where}: duplicate role name '{name}'")
        else:
            seen_names.add(name)
        if not isinstance(level, int) or isinstance(level, bool) or level < 0:
            errors.append(f"{label}: 'level' must be a non-negative int")
        elif level in seen_levels:
            errors.append(f"{where}: duplicate level {level} (levels must be total)")
        else:
            seen_levels.add(level)
        if not isinstance(permissions, list):
            errors.append(f"{label}: 'permissions' must be a list")
            permissions = []
        flags: set[str] = set()
        for flag in permissions:
            if flag not in PERMISSIONS:
                errors.append(f"{label}: unknown permission '{flag}'")
            else:
                flags.add(flag)
        if isinstance(role_id, str) and role_id and role_id not in roles:
            roles[role_id] = RoleDef(
                id=role_id,
                name=name if isinstance(name, str) else role_id,
                level=level if isinstance(level, int) and not isinstance(level, bool) else 0,
                permissions=frozenset(flags),
            )
    if "player" not in roles:
        errors.append(f"{where}: a role with id 'player' is required (the default)")
    return RolesConfig(roles=roles), errors
