"""Fail CI if a local secret or legacy V1 tree enters the V2 branch."""

import subprocess
import sys


def tracked_paths():
    result = subprocess.check_output(["git", "ls-files", "-z"])
    return {path.decode() for path in result.split(b"\0") if path}


paths = tracked_paths()
forbidden = [
    path
    for path in paths
    if path == ".env"
    or (path.startswith(".env.") and path != ".env.example")
    or path.startswith(("PT_backup_", "runtime/", "backend/core/pt_ekp/"))
    or path in {".github/workflows/deploy.yml", ".github/workflows/ci-cd.yml"}
]
if forbidden:
    print("V2 tree contains forbidden paths:", *forbidden, sep="\n", file=sys.stderr)
    raise SystemExit(1)
print("V2 tree boundary passed")
