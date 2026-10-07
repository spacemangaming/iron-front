"""Static safety and regression checks for the Vineyard Iron Front Manager."""

from __future__ import annotations

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ironfront-manager.sh"
COMPAT_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "manager.sh"


def test_vineyard_script_is_sudo_less_and_local_only():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "sudo" not in "\n".join(
        line for line in source.splitlines() if not line.startswith("#")
    )
    assert "listen_addresses = '127.0.0.1'" in source
    assert 'readonly PG_PORT="${IRON_FRONT_PG_PORT:-55432}"' in source
    assert 'install -d -m 700' in source
    assert 'chmod 600 "$DATABASE_ENV"' in source
    assert 'chmod 600 "$PGPASS_FILE"' in source
    assert source.index('MANAGER_ENV="$CONFIG_ROOT/manager.env"') < source.index(
        "set -Eeuo pipefail"
    )


def test_vineyard_script_handles_prismatoid_builds_and_server_only_installs():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "'cmake>=3.31,<4'" in source
    assert "CMAKE_POLICY_VERSION_MINIMUM=3.5" in source
    assert "--no-install-package prismatoid" in source
    assert "IRON_FRONT_WITH_CLIENT_DEPS" in source
    assert "uv run --no-sync python -m iron_front.server.cluster" in source


def test_vineyard_script_initializes_and_operates_postgres():
    source = SCRIPT.read_text(encoding="utf-8")

    for expected in (
        "initdb",
        "pg_ctl",
        "pg_isready",
        "pg_dump",
        "alembic upgrade head",
        "--auth-host=scram-sha-256",
        "setup)",
        "run)",
        "backup)",
    ):
        assert expected in source


def test_vineyard_script_provides_an_interactive_manager():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "IRON FRONT MANAGER" in source
    for command in (
        "start_server",
        "stop_server",
        "restart_server",
        "update_server",
        "show_logs",
        "doctor",
        "database_console",
        "restore_database",
        "configure_manager",
    ):
        assert f"{command}()" in source
    assert '"$confirmation" == "RESTORE"' in source
    assert 'git pull --ff-only' in source
    assert 'ironfront-manager' in source


def test_short_manager_entry_point_delegates_to_canonical_script():
    source = COMPAT_SCRIPT.read_text(encoding="utf-8")

    assert source.startswith("#!/bin/sh\n")
    assert 'exec bash "$script_dir/ironfront-manager.sh" "$@"' in source


def test_manager_reexecutes_with_bash_when_launched_through_sh():
    source = SCRIPT.read_text(encoding="utf-8")

    assert source.startswith("#!/bin/sh\n")
    assert 'if [ -z "${BASH_VERSION:-}" ]; then' in source
    assert 'exec bash "$0" "$@"' in source
