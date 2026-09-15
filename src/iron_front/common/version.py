"""Shared release identity (Phase 6.1/6.2).

`APP_VERSION` is what both binaries report and what the update
manifest's version is compared against (bump it per release --
`tools/publish_release.py --version` must match, or the client will
re-download the release it already has).

`RELEASE_PUBKEY` is the Ed25519 public key whose secret half signs
release manifests (6.2). The seed never lives in this repo: generate a
keystore seed with

    python -c "import os; print(os.urandom(32).hex())"

keep it with the release manager, and put its verify key here (the
publisher tool prints it for a given seed). `IRON_FRONT_UPDATE_PUBKEY`
overrides at runtime for self-hosted installs that sign with their own
key -- pinning is what makes a forged manifest fail closed even if the
update host itself is compromised.
"""
APP_VERSION = "0.1.0"

RELEASE_PUBKEY = "c7483f567c41f36ebbb4238e77881996723055ab019a54d53b5059e947da4ddc"
"""Ed25519 verify key (hex). Pinned: the client refuses a manifest whose
signature this key can't verify, regardless of where it came from."""
