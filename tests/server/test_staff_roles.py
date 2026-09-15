"""Staff system core (Phase 5.1): role catalog validation, effective
permissions, and the escalation rule."""
from __future__ import annotations

import pytest

from iron_front.server.staff import (
    RoleDef,
    StaffProfile,
    effective_permissions,
    role_from_json,
)


def good_roles() -> dict:
    return {
        "roles": [
            {"id": "player", "name": "Player", "level": 0, "permissions": []},
            {
                "id": "moderator",
                "name": "Moderator",
                "level": 10,
                "permissions": ["kick", "mute"],
            },
        ]
    }


def test_valid_roles_parse():
    config, errors = role_from_json(good_roles())
    assert errors == []
    assert set(config.roles) == {"player", "moderator"}


def test_unknown_permission_flag_is_an_error_not_a_silent_noop():
    data = good_roles()
    data["roles"][1]["permissions"].append("teleprot")
    _config, errors = role_from_json(data)
    assert any("unknown permission 'teleprot'" in e for e in errors)


def test_duplicate_ids_names_and_levels_are_rejected():
    data = good_roles()
    data["roles"].append(
        {"id": "moderator", "name": "Mod", "level": 10, "permissions": []}
    )
    _config, errors = role_from_json(data)
    assert any("duplicate role id" in e for e in errors)
    assert any("duplicate level" in e for e in errors)


def test_the_player_role_is_required():
    data = {"roles": [{"id": "admin", "name": "Admin", "level": 10, "permissions": []}]}
    _config, errors = role_from_json(data)
    assert any("'player' is required" in e for e in errors)


def test_effective_permissions_adds_grants_and_subtracts_revocations():
    role = RoleDef(
        id="moderator", name="Moderator", level=10, permissions=frozenset({"kick", "mute"})
    )
    assert effective_permissions(role, {"warn"}, set()) == frozenset({"kick", "mute", "warn"})
    assert effective_permissions(role, set(), {"kick"}) == frozenset({"mute"})
    # revoking something the role never had is harmless
    assert effective_permissions(role, set(), {"ban"}) == frozenset({"kick", "mute"})


def test_profiles_default_to_plain_player():
    assert StaffProfile(player_id="x").has("kick") is False
    assert StaffProfile(player_id="x").outranks(StaffProfile(player_id="y")) is False


def test_outranks_is_strict():
    mod = StaffProfile(player_id="a", level=10, permissions=frozenset({"kick"}))
    other_mod = StaffProfile(player_id="b", level=10, permissions=frozenset({"kick"}))
    admin = StaffProfile(player_id="c", level=20, permissions=frozenset({"kick", "ban"}))
    assert admin.outranks(mod)
    assert not mod.outranks(other_mod)  # equals can't moderate equals
    assert not mod.outranks(admin)


def test_shipped_roles_load():
    from iron_front.server.content.loader import ContentRegistry

    registry = ContentRegistry.load()
    assert {"player", "moderator", "admin", "owner"} <= set(registry.roles.roles)
    owner = registry.roles.roles["owner"]
    assert owner.level > registry.roles.roles["admin"].level
    assert "roles_manage" in owner.permissions
    assert "ban" not in registry.roles.roles["moderator"].permissions


def test_missing_roles_file_defaults_to_plain_player(tmp_path):
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR, ContentRegistry

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "staff_roles.json").unlink()
    registry = ContentRegistry.load(content_dir)
    assert set(registry.roles.roles) == {"player"}
    assert registry.roles.roles["player"].permissions == frozenset()


def test_a_broken_roles_file_is_an_error_when_present(tmp_path):
    import shutil

    from iron_front.server.content.loader import (
        DEFAULT_CONTENT_DIR,
        ContentError,
        ContentRegistry,
    )

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "staff_roles.json").write_text('{"roles": [{"id": "x"}]}')
    with pytest.raises(ContentError):
        ContentRegistry.load(content_dir)
