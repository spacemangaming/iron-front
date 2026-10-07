#!/usr/bin/env bash
# Compatibility entry point for the interactive Iron Front Manager.
set -Eeuo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "$script_dir/ironfront-manager.sh" "$@"
