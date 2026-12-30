# SPDX-License-Identifier: GPL-3.0-only
"""Create first-run Compose credentials in the current directory."""

import argparse
import json
import os
import secrets
import sys
from tempfile import NamedTemporaryFile


def create_env():
    """Publish a complete, private .env only if the name is still unused."""
    # Fast path for repeat invocations. The link below still resolves races.
    if os.path.lexists(".env"):
        raise FileExistsError(".env")
    keys = json.dumps({secrets.token_urlsafe(32): ["default"]})
    password = secrets.token_urlsafe(32)
    # Stage in the same directory. A hard link cannot replace another writer's
    # .env or follow a pre-existing destination symlink, even a dangling one.
    with NamedTemporaryFile(mode="w", encoding="ascii", dir=".", prefix=".env.") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(f"BB_KEYS='{keys}'\nBB_ADMIN_PASSWORD={password}\n")
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, ".env", follow_symlinks=False)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    if os.name != "posix":
        print("Run this utility in a Linux or macOS directory.", file=sys.stderr)
        return 1
    try:
        create_env()
    except FileExistsError:
        print("Refusing to overwrite an existing .env.", file=sys.stderr)
        return 1
    except OSError:
        print(
            "Could not create .env. Check write access and hard-link support.",
            file=sys.stderr,
        )
        return 1
    print("Created .env with a default-group API key and an administrator password.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
