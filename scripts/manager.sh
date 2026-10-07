#!/bin/sh
# Compatibility entry point for the interactive Iron Front Manager.
set -eu

unset CDPATH
script_dir="$(dirname "$0")"
script_dir="$(cd -P "$script_dir" && pwd)"
exec bash "$script_dir/ironfront-manager.sh" "$@"
