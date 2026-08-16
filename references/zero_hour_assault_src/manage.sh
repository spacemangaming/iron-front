#!/usr/bin/env bash
# =============================================================================
# Zero Hour Assault — Server Management Utility
# Requires: uv, screen, python3 (no sudo used anywhere)
# =============================================================================

# --- paths -------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$SCRIPT_DIR/server"
VENV_DIR="$SCRIPT_DIR/.venv"
PYTHON="$VENV_DIR/bin/python3"
CONF_FILE="$SERVER_DIR/server.conf"
DB_FILE="$SERVER_DIR/zha_players.db"
CHARS_DIR="$SERVER_DIR/chars"
BACKUP_DIR="$SCRIPT_DIR/backups"
LOG_DIR="$SERVER_DIR/logs"
ERROR_LOG="$SERVER_DIR/error.log"
ADMIN_LOG="$SERVER_DIR/adminlog.txt"
MOTD_FILE="$SERVER_DIR/motd.txt"

SCREEN_SERVER="zhaserver"
SCREEN_BOT="zhabot"
SCREEN_DASHBOARD="zhadashboard"

# --- colors ------------------------------------------------------------------
R='\033[0;31m'   # red
G='\033[0;32m'   # green
Y='\033[0;33m'   # yellow
B='\033[0;34m'   # blue
M='\033[0;35m'   # magenta
C='\033[0;36m'   # cyan
W='\033[1;37m'   # bold white
D='\033[2m'      # dim
N='\033[0m'      # reset
BOLD='\033[1m'

# =============================================================================
# Utility helpers
# =============================================================================

die()    { echo -e "${R}[ERROR]${N} $*" >&2; }
info()   { echo -e "${B}[*]${N} $*"; }
ok()     { echo -e "${G}[OK]${N} $*"; }
warn()   { echo -e "${Y}[!]${N} $*"; }
prompt() { read -rp "$(echo -e "${C}>${N} $1 ")" "$2"; }

pause() { read -rp $'\n'"$(echo -e "${D}Press Enter to continue...${N}")" _; }

hr() { echo -e "${D}────────────────────────────────────────────────────────────────${N}"; }

banner() {
    clear
    echo -e "${C}${BOLD}"
    echo "  ███████╗ ██╗  ██╗ █████╗     ███████╗███████╗██████╗ ██╗   ██╗███████╗██████╗"
    echo "       ██║ ██║  ██║██╔══██╗    ██╔════╝██╔════╝██╔══██╗██║   ██║██╔════╝██╔══██╗"
    echo "     ██╔╝  ███████║███████║    ███████╗█████╗  ██████╔╝██║   ██║█████╗  ██████╔╝"
    echo "    ██╔╝   ██╔══██║██╔══██║    ╚════██║██╔══╝  ██╔══██╗╚██╗ ██╔╝██╔══╝  ██╔══██╗"
    echo "   ███████╗██║  ██║██║  ██║    ███████║███████╗██║  ██║ ╚████╔╝ ███████╗██║  ██║"
    echo "   ╚══════╝╚═╝  ╚═╝╚═╝  ╚═╝   ╚══════╝╚══════╝╚═╝  ╚═╝  ╚═══╝  ╚══════╝╚═╝  ╚═╝"
    echo -e "${N}"
}

sub_banner() {
    banner
    echo -e "  ${W}${BOLD}$1${N}"
    hr
    echo
}

# Check if a screen session is running
screen_running() { screen -list 2>/dev/null | grep -q "\.$1"; }

# Read a key from server.conf
conf_get() {
    local key="$1" default="${2:-}"
    if [[ -f "$CONF_FILE" ]]; then
        local val
        val=$(grep -i "^${key}\s*=" "$CONF_FILE" 2>/dev/null | head -1 | cut -d'=' -f2- | xargs)
        echo "${val:-$default}"
    else
        echo "$default"
    fi
}

# Ensure venv python exists
require_python() {
    if [[ ! -x "$PYTHON" ]]; then
        die "Virtual environment not found. Run option 'Setup / Install Dependencies' first."
        return 1
    fi
}

# Run python against the DB with env vars for safety (avoids injection)
# Usage: db_py NAME=value DB=path <<'PY' ... PY
db_py() {
    require_python || return 1
    local envargs=()
    # read name=value pairs from args before the script
    while [[ $# -gt 0 && "$1" == *=* ]]; do
        envargs+=("$1"); shift
    done
    env "${envargs[@]}" DB="$DB_FILE" "$PYTHON" "$@"
}

# Quick one-liner DB query: db_query "SELECT ..."
db_query() {
    require_python || return 1
    DB="$DB_FILE" "$PYTHON" -c "
import sqlite3, os
conn = sqlite3.connect(os.environ['DB'])
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute('''$1''')
for r in cur.fetchall():
    print('\t'.join(str(v) if v is not None else '' for v in r))
conn.close()
"
}

# =============================================================================
# Server control
# =============================================================================

server_start() {
    require_python || { pause; return; }
    if screen_running "$SCREEN_SERVER"; then
        warn "Server is already running (screen: $SCREEN_SERVER)."
        pause; return
    fi
    local port; port=$(conf_get port 10000)
    info "Starting server on port $port..."
    screen -dmS "$SCREEN_SERVER" bash -c \
        "source '$VENV_DIR/bin/activate' && cd '$SERVER_DIR' && python3 zhaserver.py; echo 'Server exited.'; exec bash"
    sleep 1.5
    if screen_running "$SCREEN_SERVER"; then
        ok "Server started (screen: $SCREEN_SERVER)."
    else
        die "Server failed to start. Attach to screen or check $ERROR_LOG."
    fi
    pause
}

server_stop() {
    if ! screen_running "$SCREEN_SERVER"; then
        warn "Server is not running."
        pause; return
    fi
    info "Stopping server..."
    screen -XS "$SCREEN_SERVER" quit
    sleep 1
    ok "Server stopped."
    pause
}

server_restart() {
    info "Restarting server..."
    if screen_running "$SCREEN_SERVER"; then
        screen -XS "$SCREEN_SERVER" quit
        sleep 1.5
    fi
    server_start
}

server_attach() {
    if ! screen_running "$SCREEN_SERVER"; then
        die "Server is not running."
        pause; return
    fi
    info "Attaching to server console (Ctrl+A then D to detach)..."
    sleep 0.5
    screen -r "$SCREEN_SERVER"
}

server_status() {
    sub_banner "Server Status"
    local port; port=$(conf_get port 10000)
    local db_path; db_path=$(conf_get db_path "zha_players.db")
    local dash_port; dash_port=$(conf_get dashboard_port 8080)

    if screen_running "$SCREEN_SERVER"; then
        echo -e "  Game Server:   ${G}${BOLD}RUNNING${N}   (screen: $SCREEN_SERVER)"
    else
        echo -e "  Game Server:   ${R}${BOLD}STOPPED${N}"
    fi

    if screen_running "$SCREEN_BOT"; then
        echo -e "  Telegram Bot:  ${G}${BOLD}RUNNING${N}   (screen: $SCREEN_BOT)"
    else
        echo -e "  Telegram Bot:  ${R}STOPPED${N}"
    fi

    if screen_running "$SCREEN_DASHBOARD"; then
        echo -e "  Dashboard:     ${G}${BOLD}RUNNING${N}   (screen: $SCREEN_DASHBOARD, port: $dash_port)"
    else
        echo -e "  Dashboard:     ${R}STOPPED${N}"
    fi

    echo
    echo -e "  Game port:     ${Y}$port${N}"
    echo -e "  Config:        ${D}$CONF_FILE${N}"
    echo -e "  Database:      ${D}$DB_FILE${N}"

    if [[ -x "$PYTHON" ]]; then
        echo -e "  Python:        ${D}$("$PYTHON" -V 2>&1)${N}"
    fi

    if [[ -f "$DB_FILE" ]]; then
        echo
        hr
        require_python && DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM players")
total = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM players WHERE developer=1")
devs = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM players WHERE permaban=1")
bans = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM players WHERE paid='True' OR paid=1")
paid = cur.fetchone()[0]
print(f"  Total accounts:   {total}")
print(f"  Developers:       {devs}")
print(f"  Permabanned:      {bans}")
print(f"  Paid accounts:    {paid}")
conn.close()
PY
        db_size=$(du -sh "$DB_FILE" 2>/dev/null | cut -f1)
        echo -e "  DB file size:     ${db_size}"
    fi
    echo
    pause
}

# =============================================================================
# Telegram bot control
# =============================================================================

bot_start() {
    if screen_running "$SCREEN_BOT"; then
        warn "Bot is already running (screen: $SCREEN_BOT)."
        pause; return
    fi
    local token; token=$(conf_get telegram_bot_token "")
    if [[ -z "$token" ]]; then
        die "No telegram_bot_token set in $CONF_FILE."
        pause; return
    fi
    info "Starting Telegram bot..."
    screen -dmS "$SCREEN_BOT" bash -c \
        "source '$VENV_DIR/bin/activate' && cd '$SERVER_DIR' && python3 telegram_bot.py; echo 'Bot exited.'; exec bash"
    sleep 1
    if screen_running "$SCREEN_BOT"; then
        ok "Telegram bot started (screen: $SCREEN_BOT)."
    else
        die "Bot failed to start."
    fi
    pause
}

bot_stop() {
    if ! screen_running "$SCREEN_BOT"; then
        warn "Bot is not running."
        pause; return
    fi
    screen -XS "$SCREEN_BOT" quit
    ok "Telegram bot stopped."
    pause
}

bot_attach() {
    if ! screen_running "$SCREEN_BOT"; then
        die "Bot is not running."
        pause; return
    fi
    screen -r "$SCREEN_BOT"
}

# =============================================================================
# Dashboard control
# =============================================================================

dashboard_start() {
    if screen_running "$SCREEN_DASHBOARD"; then
        warn "Dashboard is already running."
        pause; return
    fi
    local dash_port; dash_port=$(conf_get dashboard_port 8080)
    info "Starting admin dashboard on port $dash_port..."
    local dash_pass; dash_pass=$(conf_get dashboard_password "changeme")
    local api_key;   api_key=$(conf_get dashboard_api_key "changeme_bot_key")
    local motd_f;    motd_f=$(conf_get motd_file "motd.txt")
    screen -dmS "$SCREEN_DASHBOARD" bash -c \
        "source '$VENV_DIR/bin/activate' && cd '$SERVER_DIR' && \
DASH_PASSWORD=$(printf '%q' "$dash_pass") \
DASH_API_KEY=$(printf '%q' "$api_key") \
DASH_MOTD=$(printf '%q' "$motd_f") \
DASH_PORT=$(printf '%q' "$dash_port") \
python3 -c \"
import os, time
from dashboard.app import start_dashboard
pw   = os.environ.get('DASH_PASSWORD', 'changeme')
ak   = os.environ.get('DASH_API_KEY', '')
mf   = os.environ.get('DASH_MOTD', 'motd.txt')
port = int(os.environ.get('DASH_PORT', '8080'))
start_dashboard(password=pw, api_key=ak, motd_file=mf, port=port)
while True: time.sleep(3600)
\"; echo 'Dashboard exited.'; exec bash"
    sleep 1
    if screen_running "$SCREEN_DASHBOARD"; then
        ok "Dashboard started (http://localhost:$dash_port)."
    else
        die "Dashboard failed to start."
    fi
    pause
}

dashboard_stop() {
    if ! screen_running "$SCREEN_DASHBOARD"; then
        warn "Dashboard is not running."
        pause; return
    fi
    screen -XS "$SCREEN_DASHBOARD" quit
    ok "Dashboard stopped."
    pause
}

# =============================================================================
# Player management helpers
# =============================================================================

player_exists_check() {
    local name="$1"
    NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os, sys
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT 1 FROM players WHERE name=?", (os.environ["NAME"],))
sys.exit(0 if cur.fetchone() else 1)
PY
}

player_pick() {
    # Interactive: search by prefix and return chosen name
    local query
    prompt "Search player name (prefix or full):" query
    if [[ -z "$query" ]]; then return 1; fi

    local results
    results=$(QUERY="$query" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT name FROM players WHERE name LIKE ? ORDER BY name LIMIT 20",
            (os.environ["QUERY"] + "%",))
for r in cur.fetchall():
    print(r[0])
conn.close()
PY
)
    if [[ -z "$results" ]]; then
        warn "No players found matching '$query'."
        return 1
    fi

    mapfile -t matches <<< "$results"
    if [[ ${#matches[@]} -eq 1 ]]; then
        PICKED="${matches[0]}"
        return 0
    fi

    echo
    echo -e "${W}Multiple matches:${N}"
    local i=1
    for m in "${matches[@]}"; do
        echo -e "  ${Y}$i)${N} $m"
        (( i++ ))
    done
    echo
    local choice
    prompt "Select number:" choice
    if ! [[ "$choice" =~ ^[0-9]+$ ]] || (( choice < 1 || choice > ${#matches[@]} )); then
        die "Invalid choice."
        return 1
    fi
    PICKED="${matches[$((choice-1))]}"
    return 0
}

player_show_info() {
    local name="$1"
    echo
    NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os, pickle, datetime

conn = sqlite3.connect(os.environ["DB"])
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute("SELECT * FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
if not row:
    print("  Player not found.")
    conn.close()
    exit(0)

def yn(v): return "\033[0;32mYes\033[0m" if v else "\033[0;31mNo\033[0m"
def na(v): return str(v) if v not in (None, "", "None") else "\033[2m—\033[0m"

name    = row["name"]
mail    = row["mail"] or "—"
gender  = row["gender"] or "—"
cd      = row["createdate"] or "—"
la      = row["lastactive"] or "—"
health  = row["health"]
score   = row["scorepoint"]
rank    = row["scorerank"] or "—"
pk      = row["playerkills"]
pd      = row["playerdeaths"]
bk      = row["botkills"]
tokens  = row["zhtoken"]
ep      = row["eventpoint"]
dev     = row["developer"]
paid    = row["paid"]
perm    = row["permaban"]
banr    = row["banreason"] or "—"
status  = row["status"] or "—"
lang    = row["lang"] or "—"
map_    = row["map"] or "—"
x,y,z  = row["x"], row["y"], row["z"]
weapon  = row["weapon"] or "—"
weapon2 = row["weapon2"] or "—"

# banned blob
banned_active = False
try:
    blob = row["banned"]
    if blob:
        obj = pickle.loads(blob)
        banned_active = bool(obj)
except Exception:
    pass

print(f"  \033[1;37mAccount\033[0m")
print(f"    Name:       {name}")
print(f"    Email:      {mail}")
print(f"    Gender:     {gender}")
print(f"    Created:    {na(cd)}")
print(f"    Last seen:  {na(la)}")
print(f"    Status:     {na(status)}")
print(f"    Language:   {na(lang)}")
print()
print(f"  \033[1;37mPosition\033[0m")
print(f"    Map:        {map_}   X:{x} Y:{y} Z:{z}")
print(f"    Weapon:     {weapon} / {weapon2}")
print()
print(f"  \033[1;37mStats\033[0m")
print(f"    Health:     {health}")
print(f"    Score:      {score}  ({rank})")
print(f"    PK/PD:      {pk}/{pd}   BK: {bk}")
print(f"    Tokens:     {tokens}")
print(f"    EventPts:   {ep}")
print()
print(f"  \033[1;37mPrivileges\033[0m")
print(f"    Developer:  {yn(dev)}")
print(f"    Paid:       {yn(paid)}")
print()
print(f"  \033[1;37mModeration\033[0m")
print(f"    Permabanned:{yn(perm)}")
print(f"    Banned:     {yn(banned_active)}")
print(f"    Ban reason: {banr}")
conn.close()
PY
    echo
}

player_info_menu() {
    sub_banner "Player Info"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"
    player_show_info "$name"
    pause
}

# =============================================================================
# Developer / role management
# =============================================================================

player_dev_toggle() {
    sub_banner "Developer Role (DB)"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    local result
    result=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os, sys
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT developer FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
if not row:
    print("NOTFOUND")
    sys.exit(0)
new_val = 0 if row[0] else 1
cur.execute("UPDATE players SET developer=? WHERE name=?", (new_val, os.environ["NAME"]))
conn.commit()
conn.close()
print(f"SET:{new_val}")
PY
)

    case "$result" in
        NOTFOUND) die "Player '$name' not found in DB." ;;
        SET:1)    ok  "Developer role GRANTED to '$name'." ;;
        SET:0)    warn "Developer role REVOKED from '$name'." ;;
        *)        die "Unexpected result: $result" ;;
    esac
    pause
}

player_set_dev_on() {
    # Quick: grant dev by name without toggling
    local name="$1"
    NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET developer=1 WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
PY
}

player_file_role_toggle() {
    # Roles stored as files: admin.usr / moderator.usr / builder.usr
    local name="$1" role="$2"   # role = admin | moderator | builder
    local char_dir="$CHARS_DIR/$name"
    local role_file="$char_dir/${role}.usr"

    if [[ ! -d "$char_dir" ]]; then
        mkdir -p "$char_dir"
    fi

    if [[ -f "$role_file" ]]; then
        rm -f "$role_file"
        warn "${role^} role REVOKED from '$name'."
    else
        touch "$role_file"
        ok "${role^} role GRANTED to '$name'."
    fi
}

player_roles_menu() {
    sub_banner "Manage Roles"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    # Check DB dev status
    local dev_status
    dev_status=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT developer FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
conn.close()
print(row[0] if row else 0)
PY
)

    local char_dir="$CHARS_DIR/$name"

    while true; do
        sub_banner "Roles: $name"

        local dev_label; [[ "$dev_status" == "1" ]] && dev_label="${G}ACTIVE${N}"  || dev_label="${R}inactive${N}"
        local adm_label; [[ -f "$char_dir/admin.usr" ]]     && adm_label="${G}ACTIVE${N}" || adm_label="${R}inactive${N}"
        local mod_label; [[ -f "$char_dir/moderator.usr" ]] && mod_label="${G}ACTIVE${N}" || mod_label="${R}inactive${N}"
        local bld_label; [[ -f "$char_dir/builder.usr" ]]   && bld_label="${G}ACTIVE${N}" || bld_label="${R}inactive${N}"

        echo -e "  1) Toggle Developer   (DB column)  — $dev_label"
        echo -e "  2) Toggle Admin        (file-based) — $adm_label"
        echo -e "  3) Toggle Moderator    (file-based) — $mod_label"
        echo -e "  4) Toggle Builder      (file-based) — $bld_label"
        echo -e "  5) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1)
                result=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT developer FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
new_val = 0 if (row and row[0]) else 1
cur.execute("UPDATE players SET developer=? WHERE name=?", (new_val, os.environ["NAME"]))
conn.commit()
conn.close()
print(new_val)
PY
)
                dev_status="$result"
                [[ "$result" == "1" ]] && ok "Developer GRANTED." || warn "Developer REVOKED."
                sleep 0.8
                ;;
            2) player_file_role_toggle "$name" admin;     sleep 0.8 ;;
            3) player_file_role_toggle "$name" moderator; sleep 0.8 ;;
            4) player_file_role_toggle "$name" builder;   sleep 0.8 ;;
            5) break ;;
            *) die "Invalid option." ; sleep 0.5 ;;
        esac
    done
}

# =============================================================================
# Ban / unban
# =============================================================================

player_permaban() {
    sub_banner "Permaban Player"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    local cur_ban
    cur_ban=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT permaban, banreason FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
conn.close()
if row: print(f"{row[0]}\t{row[1] or ''}")
PY
)
    local is_banned reason
    is_banned=$(echo "$cur_ban" | cut -f1)
    reason=$(echo "$cur_ban" | cut -f2-)

    if [[ "$is_banned" == "1" ]]; then
        warn "'$name' is already permabanned (reason: ${reason:-none})."
        prompt "Unban instead? (y/n):" yn
        if [[ "$yn" =~ ^[yY] ]]; then
            NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET permaban=0, banreason='' WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
PY
            ok "'$name' has been unbanned."
        fi
        pause; return
    fi

    prompt "Ban reason:" reason
    if [[ -z "$reason" ]]; then die "Reason cannot be empty."; pause; return; fi

    NAME="$name" REASON="$reason" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET permaban=1, banreason=? WHERE name=?",
             (os.environ["REASON"], os.environ["NAME"]))
conn.commit()
conn.close()
PY
    ok "'$name' has been permanently banned. Reason: $reason"
    pause
}

player_unban() {
    sub_banner "Unban Player"
    require_python || { pause; return; }
    echo
    info "Showing permabanned players:"
    echo
    DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT name, banreason FROM players WHERE permaban=1 ORDER BY name")
rows = cur.fetchall()
conn.close()
if not rows:
    print("  No permabanned players.")
else:
    for r in rows:
        print(f"  {r[0]:30s} {r[1] or '(no reason)'}")
PY
    echo
    player_pick || { pause; return; }
    local name="$PICKED"
    NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET permaban=0, banreason='' WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
PY
    ok "'$name' has been unbanned."
    pause
}

# =============================================================================
# Token management
# =============================================================================

player_tokens() {
    sub_banner "Give / Take Tokens"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    local cur_tokens
    cur_tokens=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT zhtoken FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
conn.close()
print(row[0] if row else 0)
PY
)
    echo -e "  Current tokens: ${Y}$cur_tokens${N}"
    prompt "Amount to add (negative to subtract):" amount

    if ! [[ "$amount" =~ ^-?[0-9]+$ ]]; then
        die "Invalid number."
        pause; return
    fi

    NAME="$name" AMOUNT="$amount" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("UPDATE players SET zhtoken=MAX(0, zhtoken+?) WHERE name=?",
            (int(os.environ["AMOUNT"]), os.environ["NAME"]))
cur.execute("SELECT zhtoken FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
conn.commit()
conn.close()
print(f"New balance: {row[0]}")
PY
    pause
}

# =============================================================================
# Password reset
# =============================================================================

player_reset_password() {
    sub_banner "Reset Player Password"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    prompt "New password:" newpass
    if [[ -z "$newpass" ]]; then die "Password cannot be empty."; pause; return; fi

    NAME="$name" PASS="$newpass" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET pass=? WHERE name=?",
             (os.environ["PASS"], os.environ["NAME"]))
conn.commit()
conn.close()
PY
    ok "Password for '$name' updated."
    pause
}

# =============================================================================
# Paid account
# =============================================================================

player_set_paid() {
    sub_banner "Set Paid Account"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    local cur_paid
    cur_paid=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT paid, paidmonths FROM players WHERE name=?", (os.environ["NAME"],))
row = cur.fetchone()
conn.close()
print(f"{row[0]}\t{row[1]}" if row else "0\t0")
PY
)
    local is_paid months
    is_paid=$(echo "$cur_paid" | cut -f1)
    months=$(echo "$cur_paid" | cut -f2)
    echo -e "  Current paid:   ${Y}$is_paid${N}  (months remaining: $months)"
    echo
    echo -e "  1) Grant paid (set months)"
    echo -e "  2) Revoke paid"
    echo -e "  3) Cancel"
    prompt "Select:" opt
    case "$opt" in
        1)
            prompt "How many months to grant:" m
            if ! [[ "$m" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then die "Invalid number."; pause; return; fi
            NAME="$name" MONTHS="$m" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os, time
conn = sqlite3.connect(os.environ["DB"])
months = float(os.environ["MONTHS"])
exp = int(time.time()) + int(months * 30 * 86400)
conn.execute("UPDATE players SET paid=1, paidmonths=?, paidtime=? WHERE name=?",
             (months, exp, os.environ["NAME"]))
conn.commit()
conn.close()
PY
            ok "Paid status granted to '$name' for $m month(s)."
            ;;
        2)
            NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("UPDATE players SET paid=0, paidmonths=0, paidtime=0 WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
PY
            ok "Paid status revoked from '$name'."
            ;;
        *) ;;
    esac
    pause
}

# =============================================================================
# Give tokens to everyone
# =============================================================================

mass_give_tokens() {
    sub_banner "Give Tokens to All Players"
    require_python || { pause; return; }
    prompt "Tokens to add to every account:" amount
    if ! [[ "$amount" =~ ^[0-9]+$ ]]; then die "Invalid number."; pause; return; fi
    prompt "Are you sure? (yes/no):" confirm
    if [[ "$confirm" != "yes" ]]; then info "Cancelled."; pause; return; fi

    AMOUNT="$amount" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("UPDATE players SET zhtoken=zhtoken+?", (int(os.environ["AMOUNT"]),))
conn.commit()
print(f"Updated {cur.rowcount} accounts.")
conn.close()
PY
    pause
}

# =============================================================================
# Delete account
# =============================================================================

player_delete() {
    sub_banner "Delete Player Account"
    require_python || { pause; return; }
    player_pick || { pause; return; }
    local name="$PICKED"

    warn "This will permanently delete all data for '$name'."
    prompt "Type the player name to confirm:" confirm
    if [[ "$confirm" != "$name" ]]; then die "Name mismatch. Aborted."; pause; return; fi

    NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
conn.execute("DELETE FROM players WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
PY
    # Also remove chars dir if exists
    local char_dir="$CHARS_DIR/$name"
    [[ -d "$char_dir" ]] && rm -rf "$char_dir"
    ok "Account '$name' deleted."
    pause
}

# =============================================================================
# List players
# =============================================================================

player_list() {
    sub_banner "Player List"
    require_python || { pause; return; }
    echo
    echo -e "  ${W}Sort by:${N}  1) Name  2) Score  3) Tokens  4) Last active  5) Created"
    prompt "Select:" sort_opt

    local order_col
    case "$sort_opt" in
        1) order_col="name ASC" ;;
        2) order_col="scorepoint DESC" ;;
        3) order_col="zhtoken DESC" ;;
        4) order_col="lastactive DESC" ;;
        5) order_col="createdate DESC" ;;
        *) order_col="name ASC" ;;
    esac

    local filter
    prompt "Filter name (blank for all):" filter

    echo
    ORDER="$order_col" FILTER="${filter}%" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
f = os.environ.get("FILTER", "%")
o = os.environ.get("ORDER", "name ASC")
cur.execute(f"""
    SELECT name, scorepoint, zhtoken, developer, permaban, paid, lastactive
    FROM players WHERE name LIKE ? ORDER BY {o} LIMIT 50
""", (f,))
rows = cur.fetchall()
conn.close()
print(f"  {'Name':<28} {'Score':>7} {'Tokens':>8}  {'Dev':^4} {'Ban':^4} {'Paid':^4}  Last active")
print("  " + "-"*82)
for r in rows:
    name, sc, tok, dev, ban, paid, la = r
    dev_s  = "\033[0;32mY\033[0m" if dev  else " "
    ban_s  = "\033[0;31mY\033[0m" if ban  else " "
    paid_s = "\033[0;33mY\033[0m" if paid else " "
    la = la[:16] if la else "—"
    print(f"  {name:<28} {sc:>7} {tok:>8}  {dev_s:^4} {ban_s:^4} {paid_s:^4}  {la}")
PY
    echo
    pause
}

# =============================================================================
# Server statistics
# =============================================================================

show_stats() {
    sub_banner "Server Statistics"
    require_python || { pause; return; }
    DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os

conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()

sec = "\033[1;37m"
n   = "\033[0m"
y   = "\033[0;33m"
g   = "\033[0;32m"

def q1(sql, *a):
    cur.execute(sql, a)
    r = cur.fetchone()
    return r[0] if r else 0

total   = q1("SELECT COUNT(*) FROM players")
devs    = q1("SELECT COUNT(*) FROM players WHERE developer=1")
banned  = q1("SELECT COUNT(*) FROM players WHERE permaban=1")
paid    = q1("SELECT COUNT(*) FROM players WHERE paid='True' OR paid=1 OR paid='1'")
tokens  = q1("SELECT SUM(zhtoken) FROM players")
score   = q1("SELECT SUM(scorepoint) FROM players")
pk      = q1("SELECT SUM(playerkills) FROM players")

print(f"\n  {sec}Accounts{n}")
print(f"    Total players:    {y}{total}{n}")
print(f"    Developers:       {g}{devs}{n}")
print(f"    Permabanned:      {q1('SELECT COUNT(*) FROM players WHERE permaban=1')}")
print(f"    Paid accounts:    {paid}")
print(f"\n  {sec}Economy{n}")
print(f"    Total ZH tokens:  {y}{tokens or 0:,}{n}")
print(f"\n  {sec}Combat{n}")
print(f"    Total score pts:  {score or 0:,}")
print(f"    Total PK kills:   {pk or 0:,}")

print(f"\n  {sec}Top 10 by score{n}")
cur.execute("SELECT name, scorepoint, playerkills FROM players ORDER BY scorepoint DESC LIMIT 10")
for i, r in enumerate(cur.fetchall(), 1):
    print(f"    {i:>2}. {r[0]:<25} {r[1]:>8} pts   {r[2]:>5} kills")

print(f"\n  {sec}Top 10 by tokens{n}")
cur.execute("SELECT name, zhtoken FROM players ORDER BY zhtoken DESC LIMIT 10")
for i, r in enumerate(cur.fetchall(), 1):
    print(f"    {i:>2}. {r[0]:<25} {r[1]:>10} tokens")

print(f"\n  {sec}Recently created accounts{n}")
cur.execute("SELECT name, createdate FROM players ORDER BY createdate DESC LIMIT 8")
for r in cur.fetchall():
    print(f"    {r[0]:<30} {r[1] or '—'}")

print(f"\n  {sec}Recently active{n}")
cur.execute("SELECT name, lastactive FROM players ORDER BY lastactive DESC LIMIT 8")
for r in cur.fetchall():
    print(f"    {r[0]:<30} {r[1] or '—'}")

conn.close()
PY
    echo
    pause
}

# =============================================================================
# MOTD
# =============================================================================

motd_view() {
    sub_banner "Message of the Day"
    local motd_path; motd_path=$(conf_get motd_file "motd.txt")
    local full_path="$SERVER_DIR/$motd_path"
    if [[ -f "$full_path" ]]; then
        echo -e "${Y}Current MOTD:${N}"
        echo
        cat "$full_path"
    else
        warn "MOTD file not found: $full_path"
    fi
    echo
    pause
}

motd_set() {
    sub_banner "Set Message of the Day"
    local motd_path; motd_path=$(conf_get motd_file "motd.txt")
    local full_path="$SERVER_DIR/$motd_path"

    echo -e "  Current MOTD:"
    [[ -f "$full_path" ]] && cat "$full_path" || echo "  (empty)"
    echo
    echo -e "  ${D}Enter new MOTD. Multi-line: paste and press Ctrl+D when done.${N}"
    echo -e "  ${D}Leave blank + Ctrl+D to cancel.${N}"
    echo
    local content
    content=$(cat)
    if [[ -z "$content" ]]; then
        info "Cancelled."
    else
        echo "$content" > "$full_path"
        ok "MOTD updated ($full_path)."
    fi
    pause
}

# =============================================================================
# Config editor
# =============================================================================

config_view() {
    sub_banner "Server Configuration"
    if [[ -f "$CONF_FILE" ]]; then
        echo
        while IFS= read -r line; do
            if [[ "$line" =~ ^# ]] || [[ -z "${line// }" ]]; then
                echo -e "  ${D}$line${N}"
            elif [[ "$line" =~ = ]]; then
                local key val
                key=$(echo "$line" | cut -d'=' -f1 | xargs)
                val=$(echo "$line" | cut -d'=' -f2- | xargs)
                echo -e "  ${C}$key${N} = ${Y}$val${N}"
            else
                echo "  $line"
            fi
        done < "$CONF_FILE"
        echo
    else
        warn "Config file not found: $CONF_FILE"
    fi
    pause
}

config_set_key() {
    local key="$1" val="$2"
    if [[ -f "$CONF_FILE" ]]; then
        if grep -qi "^${key}\s*=" "$CONF_FILE"; then
            sed -i "s|^${key}\s*=.*|${key} = ${val}|I" "$CONF_FILE"
        else
            echo "${key} = ${val}" >> "$CONF_FILE"
        fi
    else
        echo "${key} = ${val}" > "$CONF_FILE"
    fi
}

config_edit() {
    while true; do
        sub_banner "Edit Configuration"
        echo -e "  1) Change game server port        (current: $(conf_get port 10000))"
        echo -e "  2) Change dashboard port          (current: $(conf_get dashboard_port 8080))"
        echo -e "  3) Change dashboard password"
        echo -e "  4) Change Telegram bot token"
        echo -e "  5) Change Telegram admin IDs"
        echo -e "  6) Change bot API key"
        echo -e "  7) Change MOTD file path"
        echo -e "  8) Open config in \$EDITOR (${EDITOR:-nano})"
        echo -e "  9) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) prompt "New game port:" v;         [[ -n "$v" ]] && config_set_key port "$v" && ok "Updated." ;;
            2) prompt "New dashboard port:" v;    [[ -n "$v" ]] && config_set_key dashboard_port "$v" && ok "Updated." ;;
            3) prompt "New dashboard password:" v;[[ -n "$v" ]] && config_set_key dashboard_password "$v" && ok "Updated." ;;
            4) prompt "Telegram bot token:" v;    [[ -n "$v" ]] && config_set_key telegram_bot_token "$v" && ok "Updated." ;;
            5) prompt "Telegram admin IDs (comma separated):" v; [[ -n "$v" ]] && config_set_key telegram_admin_ids "$v" && ok "Updated." ;;
            6) prompt "Bot API key:" v;           [[ -n "$v" ]] && config_set_key dashboard_api_key "$v" && ok "Updated." ;;
            7) prompt "MOTD file path:" v;        [[ -n "$v" ]] && config_set_key motd_file "$v" && ok "Updated." ;;
            8) "${EDITOR:-nano}" "$CONF_FILE" ;;
            9) break ;;
            *) die "Invalid option." ; sleep 0.5 ;;
        esac
        sleep 0.5
    done
}

# =============================================================================
# Log viewer
# =============================================================================

logs_menu() {
    while true; do
        sub_banner "Logs"
        echo -e "  1) Tail error log           ($ERROR_LOG)"
        echo -e "  2) Tail admin log           ($ADMIN_LOG)"
        echo -e "  3) List log directory       ($LOG_DIR)"
        echo -e "  4) Clear error log"
        echo -e "  5) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1)
                if [[ -f "$ERROR_LOG" ]]; then
                    info "Showing last 50 lines (Ctrl+C to stop):"
                    tail -f -n 50 "$ERROR_LOG"
                else
                    warn "error.log not found."
                    pause
                fi
                ;;
            2)
                if [[ -f "$ADMIN_LOG" ]]; then
                    info "Showing last 50 lines:"
                    tail -n 50 "$ADMIN_LOG"
                    pause
                else
                    warn "adminlog.txt not found."
                    pause
                fi
                ;;
            3)
                if [[ -d "$LOG_DIR" ]]; then
                    ls -lth "$LOG_DIR" | head -30
                else
                    warn "Log directory not found: $LOG_DIR"
                fi
                pause
                ;;
            4)
                prompt "Clear error.log? (y/n):" yn
                [[ "$yn" =~ ^[yY] ]] && > "$ERROR_LOG" && ok "error.log cleared."
                pause
                ;;
            5) break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

# =============================================================================
# Backup
# =============================================================================

backup_create() {
    sub_banner "Backup Database"
    mkdir -p "$BACKUP_DIR"
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    local dest="$BACKUP_DIR/zha_players_${ts}.db"
    cp "$DB_FILE" "$dest"
    ok "Backup created: $dest"
    echo -e "  Size: $(du -sh "$dest" | cut -f1)"
    pause
}

backup_list() {
    sub_banner "Backups"
    if [[ ! -d "$BACKUP_DIR" ]] || [[ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]]; then
        warn "No backups found in $BACKUP_DIR."
    else
        echo -e "  ${W}Existing backups:${N}"
        echo
        ls -lth "$BACKUP_DIR"/*.db 2>/dev/null | awk '{print "  " $6, $7, $8, "  " $5, "  " $9}'
    fi
    echo
    pause
}

backup_restore() {
    sub_banner "Restore Database from Backup"
    if [[ ! -d "$BACKUP_DIR" ]]; then
        warn "No backup directory found."
        pause; return
    fi

    mapfile -t backups < <(ls -t "$BACKUP_DIR"/*.db 2>/dev/null)
    if [[ ${#backups[@]} -eq 0 ]]; then
        warn "No backups found."
        pause; return
    fi

    echo -e "  ${W}Available backups:${N}"
    local i=1
    for b in "${backups[@]}"; do
        local sz; sz=$(du -sh "$b" | cut -f1)
        echo -e "  ${Y}$i)${N} $(basename "$b")  [$sz]"
        (( i++ ))
    done
    echo
    prompt "Select backup number:" choice
    if ! [[ "$choice" =~ ^[0-9]+$ ]] || (( choice < 1 || choice > ${#backups[@]} )); then
        die "Invalid choice."
        pause; return
    fi

    local selected="${backups[$((choice-1))]}"
    warn "This will REPLACE $DB_FILE with '$selected'."
    prompt "Type 'yes' to confirm:" confirm
    if [[ "$confirm" != "yes" ]]; then info "Cancelled."; pause; return; fi

    # Back up current before restoring
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    cp "$DB_FILE" "$BACKUP_DIR/pre_restore_${ts}.db"
    cp "$selected" "$DB_FILE"
    ok "Restored from backup. Previous DB saved as pre_restore_${ts}.db."
    pause
}

# =============================================================================
# Setup / package management
# =============================================================================

setup_venv() {
    sub_banner "Setup / Install Dependencies"

    if ! command -v uv &>/dev/null; then
        die "'uv' not found in PATH. Install it from https://github.com/astral-sh/uv"
        pause; return
    fi

    info "Creating/updating virtual environment with uv..."
    uv venv "$VENV_DIR" --python 3.12 2>/dev/null || uv venv "$VENV_DIR"

    info "Installing server dependencies..."
    uv pip install --python "$VENV_DIR/bin/python3" \
        websockets \
        PyNaCl \
        requests \
        flask \
        pyfmodex

    ok "Dependencies installed."
    "$PYTHON" -V
    pause
}

setup_update_deps() {
    sub_banner "Update Dependencies"
    require_python || { pause; return; }
    info "Upgrading all packages..."
    uv pip install --python "$VENV_DIR/bin/python3" --upgrade \
        websockets PyNaCl requests flask pyfmodex
    ok "Done."
    pause
}

setup_show_packages() {
    sub_banner "Installed Packages"
    require_python || { pause; return; }
    uv pip list --python "$VENV_DIR/bin/python3" 2>/dev/null || "$PYTHON" -m pip list
    echo
    pause
}

# =============================================================================
# Quick dev-grant from name (no prompts, for scripting)
# Usage: ./manage.sh makedev <username>
# =============================================================================

cli_makedev() {
    local name="$1"
    if [[ -z "$name" ]]; then echo "Usage: $0 makedev <username>"; exit 1; fi
    if [[ ! -f "$DB_FILE" ]]; then echo "DB not found: $DB_FILE"; exit 1; fi
    require_python || exit 1
    result=$(NAME="$name" DB="$DB_FILE" "$PYTHON" - <<'PY'
import sqlite3, os, sys
conn = sqlite3.connect(os.environ["DB"])
cur = conn.cursor()
cur.execute("SELECT 1 FROM players WHERE name=?", (os.environ["NAME"],))
if not cur.fetchone():
    print("NOTFOUND"); sys.exit(1)
cur.execute("UPDATE players SET developer=1 WHERE name=?", (os.environ["NAME"],))
conn.commit()
conn.close()
print("OK")
PY
)
    if [[ "$result" == "OK" ]]; then
        echo "Developer granted to '$name'."
    else
        echo "Player '$name' not found in DB."
        exit 1
    fi
}

# =============================================================================
# Submenus
# =============================================================================

server_menu() {
    while true; do
        local srv="${R}STOPPED${N}" bot="${R}STOPPED${N}"
        screen_running "$SCREEN_SERVER" && srv="${G}RUNNING${N}"
        screen_running "$SCREEN_BOT"    && bot="${G}RUNNING${N}"

        sub_banner "Server Control"
        echo -e "  Game server:    $srv"
        echo -e "  Telegram bot:   $bot"
        echo
        echo -e "  1) Start game server"
        echo -e "  2) Stop game server"
        echo -e "  3) Restart game server"
        echo -e "  4) Attach to server console"
        echo -e "  5) Start Telegram bot"
        echo -e "  6) Stop Telegram bot"
        echo -e "  7) Attach to bot console"
        echo -e "  8) Start admin dashboard"
        echo -e "  9) Stop admin dashboard"
        echo -e "  0) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) server_start ;;
            2) server_stop ;;
            3) server_restart ;;
            4) server_attach ;;
            5) bot_start ;;
            6) bot_stop ;;
            7) bot_attach ;;
            8) dashboard_start ;;
            9) dashboard_stop ;;
            0) break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

player_menu() {
    while true; do
        sub_banner "Player Management"
        echo -e "  1) Search / view player info"
        echo -e "  2) Manage roles (developer / admin / mod / builder)"
        echo -e "  3) Grant developer role (DB)"
        echo -e "  4) Permaban a player"
        echo -e "  5) Unban a player"
        echo -e "  6) Give / take tokens"
        echo -e "  7) Give tokens to ALL players"
        echo -e "  8) Reset player password"
        echo -e "  9) Set paid account"
        echo -e "  10) List all players"
        echo -e "  11) Delete player account"
        echo -e "  0) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1)  player_info_menu ;;
            2)  player_roles_menu ;;
            3)  player_dev_toggle ;;
            4)  player_permaban ;;
            5)  player_unban ;;
            6)  player_tokens ;;
            7)  mass_give_tokens ;;
            8)  player_reset_password ;;
            9)  player_set_paid ;;
            10) player_list ;;
            11) player_delete ;;
            0)  break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

backup_menu() {
    while true; do
        sub_banner "Backup & Restore"
        echo -e "  1) Create backup now"
        echo -e "  2) List backups"
        echo -e "  3) Restore from backup"
        echo -e "  0) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) backup_create ;;
            2) backup_list ;;
            3) backup_restore ;;
            0) break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

setup_menu() {
    while true; do
        sub_banner "Setup & Packages"
        echo -e "  1) Create/rebuild venv + install deps"
        echo -e "  2) Update deps"
        echo -e "  3) Show installed packages"
        echo -e "  0) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) setup_venv ;;
            2) setup_update_deps ;;
            3) setup_show_packages ;;
            0) break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

motd_menu() {
    while true; do
        sub_banner "MOTD"
        echo -e "  1) View current MOTD"
        echo -e "  2) Set new MOTD"
        echo -e "  0) Back"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) motd_view ;;
            2) motd_set ;;
            0) break ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

# =============================================================================
# Main menu
# =============================================================================

main_menu() {
    while true; do
        local srv="${R}STOPPED${N}"
        screen_running "$SCREEN_SERVER" && srv="${G}RUNNING${N}"

        banner
        echo -e "  Game server: $srv"
        hr
        echo -e "  ${W}1)${N} Server Control    (start / stop / bot / dashboard)"
        echo -e "  ${W}2)${N} Player Management  (roles, bans, tokens, passwords)"
        echo -e "  ${W}3)${N} Server Statistics"
        echo -e "  ${W}4)${N} Server Status"
        echo -e "  ${W}5)${N} MOTD"
        echo -e "  ${W}6)${N} Configuration"
        echo -e "  ${W}7)${N} Logs"
        echo -e "  ${W}8)${N} Backup & Restore"
        echo -e "  ${W}9)${N} Setup / Packages"
        echo -e "  ${W}q)${N} Quit"
        echo
        prompt "Select:" opt
        case "$opt" in
            1) server_menu ;;
            2) player_menu ;;
            3) show_stats ;;
            4) server_status ;;
            5) motd_menu ;;
            6) config_edit ;;
            7) logs_menu ;;
            8) backup_menu ;;
            9) setup_menu ;;
            q|Q|0) echo -e "${G}Goodbye.${N}"; exit 0 ;;
            *) die "Invalid option."; sleep 0.5 ;;
        esac
    done
}

# =============================================================================
# Entry point — supports CLI shortcuts
# =============================================================================

case "${1:-}" in
    makedev)   cli_makedev "${2:-}" ;;
    start)     server_start ;;
    stop)      server_stop ;;
    restart)   server_restart ;;
    status)    server_status ;;
    bot-start) bot_start ;;
    bot-stop)  bot_stop ;;
    backup)    backup_create ;;
    stats)     show_stats ;;
    "")        main_menu ;;
    *)
        echo "Usage: $0 [command]"
        echo "  (no args)          Interactive menu"
        echo "  makedev <name>     Grant developer role to player"
        echo "  start              Start game server"
        echo "  stop               Stop game server"
        echo "  restart            Restart game server"
        echo "  status             Show status"
        echo "  bot-start          Start Telegram bot"
        echo "  bot-stop           Stop Telegram bot"
        echo "  backup             Create DB backup"
        echo "  stats              Show server statistics"
        exit 1
        ;;
esac
