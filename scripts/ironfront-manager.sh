#!/bin/sh
# shellcheck shell=bash
# Some shared-shell users invoke scripts with `sh`, which ignores the shebang.
# Keep this prelude POSIX-compatible and re-exec the manager with Bash before
# any Bash-only syntax or strict-mode options are parsed.
if [ -z "${BASH_VERSION:-}" ]; then
    if command -v bash >/dev/null 2>&1; then
        exec bash "$0" "$@"
    fi
    printf '%s\n' 'Iron Front Manager requires Bash, but bash was not found.' >&2
    exit 1
fi

# Interactive Iron Front Manager for a sudo-less Vineyard shell account.
#
# Interactive manager:
#   ./scripts/ironfront-manager.sh
#
# Start the game server after setup:
#   ./scripts/ironfront-manager.sh start
#
# Optional full client dependency install (not needed by the server):
#   IRON_FRONT_WITH_CLIENT_DEPS=1 ./scripts/ironfront-manager.sh setup
#
# Resolve configuration paths before enabling nounset. This also keeps the
# manager compatible with older Bash releases and deliberately sparse login
# environments used by shared shell hosts.
: "${HOME:?HOME must be set to run Iron Front Manager}"
CONFIG_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}/iron-front"
MANAGER_ENV="$CONFIG_ROOT/manager.env"

set -Eeuo pipefail

umask 077
export PATH="$HOME/.local/bin:$PATH"

readonly CONFIG_ROOT MANAGER_ENV
if [ -f "$MANAGER_ENV" ]; then
    # This is a manager-generated file owned by the current account.
    # shellcheck disable=SC1090
    source "$MANAGER_ENV"
fi

readonly PG_VERSION="${IRON_FRONT_PG_VERSION:-18.6}"
readonly PG_PORT="${IRON_FRONT_PG_PORT:-55432}"
readonly SERVER_PORT="${IRON_FRONT_SERVER_PORT:-5029}"
readonly SERVER_REGIONS="${IRON_FRONT_SERVER_REGIONS:-4}"
readonly APP_DB_USER="iron_front"
readonly APP_DB_NAME="iron_front"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
readonly REPO_ROOT="${IRON_FRONT_ROOT:-$(cd -- "$SCRIPT_DIR/.." && pwd)}"
readonly STATE_ROOT="${IRON_FRONT_STATE_ROOT:-$HOME/.local/share/iron-front}"
readonly SOURCE_ROOT="$STATE_ROOT/src"
readonly PG_PREFIX="$STATE_ROOT/postgresql-$PG_VERSION"
readonly PG_CURRENT="$STATE_ROOT/postgresql"
readonly PG_BIN="$PG_CURRENT/bin"
readonly PGDATA="$STATE_ROOT/postgres-data"
readonly PGSOCKET="$STATE_ROOT/run/postgres"
readonly PGLOG="$STATE_ROOT/log/postgresql.log"
readonly SERVER_LOG="$STATE_ROOT/log/server.log"
readonly SERVER_PID_FILE="$STATE_ROOT/run/server.pid"
readonly BACKUP_DIR="$STATE_ROOT/backups"
readonly DATABASE_ENV="$CONFIG_ROOT/database.env"
readonly PGPASS_FILE="$CONFIG_ROOT/pgpass"

log() {
    printf '[vineyard] %s\n' "$*"
}

die() {
    printf '[vineyard] error: %s\n' "$*" >&2
    exit 1
}

have() {
    command -v "$1" >/dev/null 2>&1
}

create_directories() {
    install -d -m 700 \
        "$STATE_ROOT" \
        "$SOURCE_ROOT" \
        "$STATE_ROOT/run" \
        "$PGSOCKET" \
        "$STATE_ROOT/log" \
        "$BACKUP_DIR" \
        "$CONFIG_ROOT" \
        "$HOME/.local/bin"
}

install_uv() {
    export PATH="$HOME/.local/bin:$PATH"
    if have uv; then
        return
    fi

    have curl || die "curl is required to install uv"
    log "installing uv under $HOME/.local/bin"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$HOME/.local/bin" sh
    have uv || die "uv installation completed but uv is not on PATH"
}

install_cmake_toolchain() {
    # Prismatoid requires CMake >=3.31. Pinning below CMake 4 also avoids the
    # removed-policy compatibility error emitted by older downloaded CMake
    # dependencies. The explicit policy floor fixes those dependencies when
    # Prismatoid must be built from its sdist on an older Linux host.
    log "installing the user-local Prismatoid build toolchain"
    uv tool install --force 'cmake>=3.31,<4'
    uv tool install --force ninja

    local uv_bin
    uv_bin="$(uv tool dir --bin)"
    export PATH="$uv_bin:$HOME/.local/bin:$PATH"
    export CMAKE_GENERATOR=Ninja
    export CMAKE_POLICY_VERSION_MINIMUM=3.5
    export CMAKE_ARGS="${CMAKE_ARGS:+$CMAKE_ARGS }-DCMAKE_POLICY_VERSION_MINIMUM=3.5"

    cmake --version
    ninja --version
}

install_project_dependencies() {
    install_uv
    uv python install 3.12
    install_cmake_toolchain

    cd "$REPO_ROOT"
    if [[ "${IRON_FRONT_WITH_CLIENT_DEPS:-0}" == "1" ]]; then
        log "installing server and client dependencies"
        uv sync --locked --no-dev
    else
        # Prismatoid, FMOD, and pygame are client-only. Skipping them is the
        # reliable headless-server fix for hosts whose old glibc forces uv to
        # compile Prismatoid instead of selecting its manylinux wheel.
        log "installing headless server dependencies (client audio stack omitted)"
        uv sync \
            --locked \
            --no-dev \
            --no-install-package prismatoid \
            --no-install-package pyfmodex \
            --no-install-package pygame-ce
    fi
}

require_postgres_build_tools() {
    local missing=()
    local command_name
    for command_name in curl tar gzip make perl sha256sum; do
        have "$command_name" || missing+=("$command_name")
    done
    if ! have cc && ! have gcc; then
        missing+=("cc/gcc")
    fi
    if ((${#missing[@]})); then
        die "missing PostgreSQL build tools: ${missing[*]}"
    fi
}

install_postgres() {
    if [[ -x "$PG_PREFIX/bin/postgres" ]]; then
        log "PostgreSQL $PG_VERSION is already installed"
        ln -sfn "$PG_PREFIX" "$PG_CURRENT"
        return
    fi

    require_postgres_build_tools
    local archive="postgresql-$PG_VERSION.tar.gz"
    local source_dir="$SOURCE_ROOT/postgresql-$PG_VERSION"
    local base_url="https://ftp.postgresql.org/pub/source/v$PG_VERSION"

    log "downloading PostgreSQL $PG_VERSION"
    curl -fL "$base_url/$archive" -o "$SOURCE_ROOT/$archive"
    curl -fL "$base_url/$archive.sha256" -o "$SOURCE_ROOT/$archive.sha256"
    (
        cd "$SOURCE_ROOT"
        sha256sum -c "$archive.sha256"
    )

    if [[ ! -d "$source_dir" ]]; then
        tar -xzf "$SOURCE_ROOT/$archive" -C "$SOURCE_ROOT"
    fi

    log "building PostgreSQL under $PG_PREFIX as the current user"
    (
        cd "$source_dir"
        ./configure \
            --prefix="$PG_PREFIX" \
            --without-icu \
            --without-readline \
            --without-zlib
        make -j "${IRON_FRONT_BUILD_JOBS:-1}"
        make install
    )
    ln -sfn "$PG_PREFIX" "$PG_CURRENT"
}

initialize_database_cluster() {
    if [[ -f "$PGDATA/PG_VERSION" ]]; then
        log "PostgreSQL data directory is already initialized"
        return
    fi

    local admin_user
    admin_user="$(id -un)"
    log "initializing PostgreSQL data under $PGDATA"
    "$PG_BIN/initdb" \
        -D "$PGDATA" \
        --username="$admin_user" \
        --auth-local=trust \
        --auth-host=scram-sha-256

    cat >>"$PGDATA/postgresql.conf" <<EOF

# Iron Front Vineyard user-space database
listen_addresses = '127.0.0.1'
port = $PG_PORT
unix_socket_directories = '$PGSOCKET'
max_connections = 30
shared_buffers = '128MB'
EOF
}

start_database() {
    [[ -x "$PG_BIN/pg_ctl" ]] || die "PostgreSQL is not installed; run '$0 setup'"
    [[ -f "$PGDATA/PG_VERSION" ]] || die "PostgreSQL is not initialized; run '$0 setup'"
    install -d -m 700 "$PGSOCKET" "$(dirname -- "$PGLOG")"

    if "$PG_BIN/pg_ctl" -D "$PGDATA" status >/dev/null 2>&1; then
        log "PostgreSQL is already running"
        return
    fi

    log "starting PostgreSQL on 127.0.0.1:$PG_PORT"
    "$PG_BIN/pg_ctl" -D "$PGDATA" -l "$PGLOG" start

    local attempt
    for ((attempt = 1; attempt <= 30; attempt++)); do
        if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PG_PORT" >/dev/null 2>&1; then
            return
        fi
        sleep 1
    done
    die "PostgreSQL did not become ready; inspect $PGLOG"
}

stop_database() {
    [[ -x "$PG_BIN/pg_ctl" ]] || die "PostgreSQL is not installed"
    if ! "$PG_BIN/pg_ctl" -D "$PGDATA" status >/dev/null 2>&1; then
        log "PostgreSQL is already stopped"
        return
    fi
    "$PG_BIN/pg_ctl" -D "$PGDATA" stop -m fast
}

write_database_credentials() {
    local db_password
    if [[ -f "$DATABASE_ENV" ]]; then
        # This file is generated by us and is mode 0600. Loading it keeps a
        # rerun idempotent instead of rotating the database password.
        # shellcheck disable=SC1090
        source "$DATABASE_ENV"
        db_password="${IRON_FRONT_DB_PASSWORD:-}"
        [[ -n "$db_password" ]] || die "$DATABASE_ENV does not contain IRON_FRONT_DB_PASSWORD"
    else
        have openssl || die "openssl is required to generate the database password"
        db_password="$(openssl rand -hex 32)"
    fi

    local admin_user
    admin_user="$(id -un)"
    "$PG_BIN/psql" \
        -h "$PGSOCKET" \
        -p "$PG_PORT" \
        -U "$admin_user" \
        -d postgres \
        -v ON_ERROR_STOP=1 \
        --set=app_password="$db_password" <<'SQL'
SELECT format('CREATE ROLE iron_front LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'iron_front')
\gexec
ALTER ROLE iron_front PASSWORD :'app_password';

SELECT 'CREATE DATABASE iron_front OWNER iron_front'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'iron_front')
\gexec
SQL

    cat >"$DATABASE_ENV" <<EOF
export IRON_FRONT_DB_PASSWORD='$db_password'
export IRON_FRONT_DATABASE_URL='postgresql+asyncpg://$APP_DB_USER:$db_password@127.0.0.1:$PG_PORT/$APP_DB_NAME'
EOF
    chmod 600 "$DATABASE_ENV"

    printf '127.0.0.1:%s:%s:%s:%s\n' \
        "$PG_PORT" "$APP_DB_NAME" "$APP_DB_USER" "$db_password" >"$PGPASS_FILE"
    chmod 600 "$PGPASS_FILE"
}

load_database_environment() {
    [[ -f "$DATABASE_ENV" ]] || die "database environment is missing; run '$0 setup'"
    # shellcheck disable=SC1090
    source "$DATABASE_ENV"
    export PGPASSFILE="$PGPASS_FILE"
}

run_migrations() {
    load_database_environment
    cd "$REPO_ROOT"
    log "applying Alembic migrations"
    uv run --no-sync alembic upgrade head
}

install_manager_command() {
    local launcher="$HOME/.local/bin/ironfront-manager"
    cat >"$launcher" <<EOF
#!/usr/bin/env bash
exec "$REPO_ROOT/scripts/ironfront-manager.sh" "\$@"
EOF
    chmod 700 "$launcher"
    log "manager command installed at $launcher"
}

setup() {
    create_directories
    install_project_dependencies
    install_postgres
    initialize_database_cluster
    start_database
    write_database_credentials
    run_migrations
    install_manager_command

    log "setup complete"
    log "database: 127.0.0.1:$PG_PORT/$APP_DB_NAME"
    log "credentials: $DATABASE_ENV (mode 0600; do not commit it)"
    log "open manager: ironfront-manager"
}

run_server_foreground() {
    create_directories
    start_database
    load_database_environment
    cd "$REPO_ROOT"
    run_migrations
    log "starting Iron Front on port $SERVER_PORT with $SERVER_REGIONS regions"
    exec uv run --no-sync python -m iron_front.server.cluster \
        --regions "$SERVER_REGIONS" \
        --port "$SERVER_PORT"
}

server_is_running() {
    [[ -f "$SERVER_PID_FILE" ]] || return 1
    local pid
    pid="$(<"$SERVER_PID_FILE")"
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" >/dev/null 2>&1 || return 1

    # Refuse to treat a recycled PID as Iron Front.
    local command_line
    command_line="$(ps -p "$pid" -o args= 2>/dev/null || true)"
    [[ "$command_line" == *"iron_front.server.cluster"* ]]
}

start_server() {
    create_directories
    if server_is_running; then
        log "Iron Front is already running with PID $(<"$SERVER_PID_FILE")"
        return
    fi
    rm -f "$SERVER_PID_FILE"
    start_database
    load_database_environment
    run_migrations

    log "starting Iron Front on port $SERVER_PORT with $SERVER_REGIONS regions"
    (
        cd "$REPO_ROOT"
        nohup uv run --no-sync python -m iron_front.server.cluster \
            --regions "$SERVER_REGIONS" \
            --port "$SERVER_PORT" \
            >>"$SERVER_LOG" 2>&1 &
        printf '%s\n' "$!" >"$SERVER_PID_FILE"
    )

    sleep 2
    if ! server_is_running; then
        rm -f "$SERVER_PID_FILE"
        tail -n 50 "$SERVER_LOG" >&2 || true
        die "Iron Front exited during startup"
    fi
    log "Iron Front started with PID $(<"$SERVER_PID_FILE")"
}

stop_server() {
    if ! server_is_running; then
        rm -f "$SERVER_PID_FILE"
        log "Iron Front is already stopped"
        return
    fi

    local pid
    pid="$(<"$SERVER_PID_FILE")"
    log "stopping Iron Front PID $pid"
    kill -TERM "$pid"
    local attempt
    for attempt in {1..30}; do
        if ! kill -0 "$pid" >/dev/null 2>&1; then
            rm -f "$SERVER_PID_FILE"
            log "Iron Front stopped"
            return
        fi
        sleep 1
    done
    die "Iron Front did not stop after 30 seconds; PID $pid was not force-killed"
}

restart_server() {
    stop_server
    start_server
}

server_status() {
    if server_is_running; then
        log "Iron Front: running (PID $(<"$SERVER_PID_FILE"), port $SERVER_PORT)"
        return 0
    fi
    log "Iron Front: stopped"
    return 1
}

show_status() {
    local result=0
    server_status || result=1
    if [[ -x "$PG_BIN/pg_ctl" ]] && "$PG_BIN/pg_ctl" -D "$PGDATA" status; then
        "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PG_PORT" || result=1
    else
        log "PostgreSQL: stopped or not installed"
        result=1
    fi
    return "$result"
}

show_logs() {
    create_directories
    touch "$SERVER_LOG"
    log "following $SERVER_LOG (press Ctrl+C to return)"
    tail -n 100 -f "$SERVER_LOG" || true
}

show_postgres_logs() {
    create_directories
    touch "$PGLOG"
    log "following $PGLOG (press Ctrl+C to return)"
    tail -n 100 -f "$PGLOG" || true
}

update_server() {
    cd "$REPO_ROOT"
    have git || die "git is required to update Iron Front"
    if [[ -n "$(git status --porcelain)" ]]; then
        die "the repository has local changes; commit or preserve them before updating"
    fi

    local was_running=0
    server_is_running && was_running=1
    ((was_running == 0)) || stop_server
    log "updating Iron Front with a fast-forward-only pull"
    git pull --ff-only
    install_project_dependencies
    start_database
    run_migrations
    ((was_running == 0)) || start_server
}

list_backups() {
    create_directories
    local backups=("$BACKUP_DIR"/iron-front-*.dump)
    if [[ ! -e "${backups[0]}" ]]; then
        log "no backups found in $BACKUP_DIR"
        return 1
    fi
    ls -lhtr "${backups[@]}"
}

restore_database() {
    local backup="${1:-}"
    [[ -n "$backup" ]] || die "restore requires a backup file"
    backup="$(cd -- "$(dirname -- "$backup")" && pwd)/$(basename -- "$backup")"
    [[ -f "$backup" ]] || die "backup not found: $backup"
    [[ "$backup" == "$BACKUP_DIR"/* ]] || die "backup must be inside $BACKUP_DIR"

    local was_running=0
    server_is_running && was_running=1
    ((was_running == 0)) || stop_server
    backup_database
    load_database_environment
    log "restoring $backup"
    "$PG_BIN/pg_restore" \
        -h 127.0.0.1 \
        -p "$PG_PORT" \
        -U "$APP_DB_USER" \
        -d "$APP_DB_NAME" \
        --clean \
        --if-exists \
        --no-owner \
        "$backup"
    run_migrations
    ((was_running == 0)) || start_server
    log "restore complete"
}

database_console() {
    start_database
    load_database_environment
    "$PG_BIN/psql" \
        -h 127.0.0.1 \
        -p "$PG_PORT" \
        -U "$APP_DB_USER" \
        -d "$APP_DB_NAME"
}

configure_manager() {
    create_directories
    local game_port regions retention
    read -r -p "Game port [$SERVER_PORT]: " game_port
    read -r -p "Worker regions [$SERVER_REGIONS]: " regions
    read -r -p "Backup retention days [${IRON_FRONT_BACKUP_RETENTION_DAYS:-14}]: " retention
    game_port="${game_port:-$SERVER_PORT}"
    regions="${regions:-$SERVER_REGIONS}"
    retention="${retention:-${IRON_FRONT_BACKUP_RETENTION_DAYS:-14}}"
    if [[ ! "$game_port" =~ ^[0-9]+$ ]] || ((game_port < 1024 || game_port > 65535)); then
        die "game port must be between 1024 and 65535"
    fi
    if [[ ! "$regions" =~ ^[0-9]+$ ]] || ((regions < 1 || regions > 64)); then
        die "worker regions must be between 1 and 64"
    fi
    if [[ ! "$retention" =~ ^[0-9]+$ ]] || ((retention < 1 || retention > 3650)); then
        die "backup retention must be between 1 and 3650 days"
    fi

    cat >"$MANAGER_ENV" <<EOF
export IRON_FRONT_SERVER_PORT='$game_port'
export IRON_FRONT_SERVER_REGIONS='$regions'
export IRON_FRONT_BACKUP_RETENTION_DAYS='$retention'
EOF
    chmod 600 "$MANAGER_ENV"
    log "settings saved; restart the manager to apply them"
}

doctor() {
    local failures=0
    log "Iron Front Manager diagnostics"
    printf 'Repository: %s\nState: %s\nConfig: %s\n' "$REPO_ROOT" "$STATE_ROOT" "$CONFIG_ROOT"
    for command_name in git curl tar make perl openssl uv cmake ninja; do
        if have "$command_name"; then
            printf '  [ok] %s: %s\n' "$command_name" "$(command -v "$command_name")"
        else
            printf '  [missing] %s\n' "$command_name"
            failures=$((failures + 1))
        fi
    done
    if [[ -x "$PG_BIN/postgres" ]]; then
        printf '  [ok] PostgreSQL: %s\n' "$("$PG_BIN/postgres" --version)"
    else
        printf '  [missing] PostgreSQL\n'
        failures=$((failures + 1))
    fi
    if [[ -f "$DATABASE_ENV" ]]; then
        printf '  [ok] database credentials exist\n'
    else
        printf '  [missing] database credentials\n'
        failures=$((failures + 1))
    fi
    show_status || true
    df -h "$STATE_ROOT" || true
    have free && free -h || true

    if [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
        if "$REPO_ROOT/.venv/bin/python" -c "import iron_front.server.cluster"; then
            printf '  [ok] Iron Front server import\n'
        else
            printf '  [failed] Iron Front server import\n'
            failures=$((failures + 1))
        fi
    else
        printf '  [missing] project virtual environment\n'
        failures=$((failures + 1))
    fi
    ((failures == 0)) || die "$failures diagnostic check(s) failed"
    log "all diagnostic checks passed"
}

backup_database() {
    create_directories
    start_database
    load_database_environment
    local backup
    backup="$BACKUP_DIR/iron-front-$(date -u +%Y%m%dT%H%M%SZ).dump"
    "$PG_BIN/pg_dump" \
        -h 127.0.0.1 \
        -p "$PG_PORT" \
        -U "$APP_DB_USER" \
        -d "$APP_DB_NAME" \
        -Fc \
        -f "$backup"
    find "$BACKUP_DIR" -type f -name 'iron-front-*.dump' \
        -mtime "+${IRON_FRONT_BACKUP_RETENTION_DAYS:-14}" -delete
    log "backup written to $backup"
}

status() {
    if [[ -x "$PG_BIN/pg_ctl" ]] && "$PG_BIN/pg_ctl" -D "$PGDATA" status; then
        "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PG_PORT"
    else
        return 1
    fi
}

pause_menu() {
    printf '\n'
    read -r -p "Press Enter to return to the manager..." _ || true
}

manager_action() {
    if ! "$SCRIPT_DIR/ironfront-manager.sh" "$@"; then
        log "command failed; review the output above"
    fi
}

choose_backup_to_restore() {
    create_directories
    local backups=("$BACKUP_DIR"/iron-front-*.dump)
    if [[ ! -e "${backups[0]}" ]]; then
        log "no backups are available"
        return
    fi

    local index=1
    local backup
    printf '\nAvailable backups:\n'
    for backup in "${backups[@]}"; do
        printf '  %d) %s\n' "$index" "$(basename -- "$backup")"
        index=$((index + 1))
    done
    printf '  0) Cancel\n'

    local choice confirmation
    read -r -p "Backup number: " choice
    [[ "$choice" =~ ^[0-9]+$ ]] || { log "invalid selection"; return; }
    ((choice != 0)) || return
    ((choice >= 1 && choice <= ${#backups[@]})) || { log "invalid selection"; return; }
    backup="${backups[choice - 1]}"
    printf 'This will replace the current database with %s.\n' "$(basename -- "$backup")"
    read -r -p "Type RESTORE to continue: " confirmation
    [[ "$confirmation" == "RESTORE" ]] || { log "restore cancelled"; return; }
    restore_database "$backup"
}

interactive_manager() {
    trap 'printf "\n"' INT
    while true; do
        if have clear && [[ -t 1 ]]; then
            clear
        fi
        cat <<'EOF'
============================================================
                    IRON FRONT MANAGER
============================================================
  1) Initial setup / repair installation
  2) Start Iron Front
  3) Stop Iron Front
  4) Restart Iron Front
  5) Show server and database status
  6) Follow Iron Front logs
  7) Follow PostgreSQL logs
  8) Update Iron Front from Git
  9) Run database migrations
 10) Back up database
 11) List database backups
 12) Restore database backup
 13) Open PostgreSQL console
 14) Configure manager
 15) Run diagnostics
 16) Start PostgreSQL
 17) Stop PostgreSQL
  0) Exit
============================================================
EOF
        local choice
        read -r -p "Select an option: " choice || return
        printf '\n'
        case "$choice" in
            1) manager_action setup; pause_menu ;;
            2) manager_action start; pause_menu ;;
            3) manager_action stop; pause_menu ;;
            4) manager_action restart; pause_menu ;;
            5) manager_action status; pause_menu ;;
            6) manager_action logs ;;
            7) manager_action db-logs ;;
            8) manager_action update; pause_menu ;;
            9) manager_action migrate; pause_menu ;;
            10) manager_action backup; pause_menu ;;
            11) manager_action backups; pause_menu ;;
            12) manager_action restore-menu; pause_menu ;;
            13) manager_action db-console; pause_menu ;;
            14) manager_action configure; pause_menu ;;
            15) manager_action doctor; pause_menu ;;
            16) manager_action start-db; pause_menu ;;
            17) manager_action stop-db; pause_menu ;;
            0) trap - INT; return ;;
            *) log "unknown option: $choice"; pause_menu ;;
        esac
    done
}

usage() {
    cat <<EOF
Usage: $0 [COMMAND]

With no command, opens the interactive Iron Front Manager.

Commands:
  setup       Install dependencies/PostgreSQL, create directories and DB, migrate
  start       Start Iron Front in the background
  stop        Stop Iron Front cleanly
  restart     Restart Iron Front
  run         Run Iron Front in the foreground
  start-db    Start PostgreSQL only
  stop-db     Stop PostgreSQL cleanly
  status      Show Iron Front and PostgreSQL status
  logs        Follow the Iron Front server log
  db-logs     Follow the PostgreSQL log
  update      Fast-forward Git, refresh dependencies, migrate, and restart
  migrate     Apply Iron Front database migrations
  backup      Create a compressed database backup and prune old backups
  backups     List database backups
  restore F   Restore a backup from the managed backup directory
  db-console  Open an interactive psql console
  configure   Set game port, worker count, and backup retention
  doctor      Check the complete Vineyard installation

Environment overrides:
  IRON_FRONT_WITH_CLIENT_DEPS=1  Build client deps including Prismatoid
  IRON_FRONT_PG_PORT=55432       PostgreSQL localhost port
  IRON_FRONT_SERVER_PORT=5029    Public Iron Front server port
  IRON_FRONT_SERVER_REGIONS=4    Zone worker count
  IRON_FRONT_BUILD_JOBS=1        PostgreSQL compilation parallelism
EOF
}

case "${1:-}" in
    "") interactive_manager ;;
    setup) setup ;;
    start) start_server ;;
    stop) stop_server ;;
    restart) restart_server ;;
    run) run_server_foreground ;;
    start-db) create_directories; start_database ;;
    stop-db) stop_database ;;
    status) show_status ;;
    logs) show_logs ;;
    db-logs) show_postgres_logs ;;
    update) update_server ;;
    migrate) start_database; run_migrations ;;
    backup) backup_database ;;
    backups) list_backups ;;
    restore) restore_database "${2:-}" ;;
    restore-menu) choose_backup_to_restore ;;
    db-console) database_console ;;
    configure) configure_manager ;;
    doctor) doctor ;;
    *) usage; exit 2 ;;
esac
