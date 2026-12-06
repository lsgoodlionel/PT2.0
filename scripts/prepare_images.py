"""Probe image registries, pull from the fastest reachable source, verify official identity.

The mirror is an execution-time candidate, never a Dockerfile or production default.
Only images missing locally are downloaded.
"""

import subprocess
import time
import urllib.error
import urllib.request


IMAGES = ("python:3.12-alpine", "postgres:16-alpine", "nginx:1.27-alpine")
SOURCES = (
    ("Docker Hub", "https://registry-1.docker.io/v2/", ""),
    ("DaoCloud candidate", "https://docker.m.daocloud.io/v2/", "docker.m.daocloud.io/library/"),
)


def has_image(ref):
    return subprocess.run(["docker", "image", "inspect", ref], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def image_id(ref):
    return subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", ref], text=True).strip()


def probe(name, url, prefix):
    started = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=6) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except (OSError, TimeoutError):
        print(f"{name}: unavailable")
        return None
    elapsed = time.monotonic() - started
    reachable = status in (200, 401)
    print(f"{name}: HTTP {status}, {elapsed:.2f}s, usable={reachable}")
    return (elapsed, prefix) if reachable else None


missing = [ref for ref in IMAGES if not has_image(ref)]
if not missing:
    print("All required images are local; no download needed")
else:
    candidates = [result for name, url, prefix in SOURCES if (result := probe(name, url, prefix))]
    if not candidates:
        raise SystemExit("No verified image registry is reachable")
    _elapsed, prefix = min(candidates)
    for official in missing:
        if prefix:
            mirror = prefix + official
            subprocess.run(["docker", "pull", mirror], check=True)
            subprocess.run(["docker", "pull", official], check=True)
            if image_id(mirror) != image_id(official):
                raise SystemExit(f"Image identity mismatch for {official}")
            print(f"Verified mirror and official image identity: {official}")
        else:
            subprocess.run(["docker", "pull", official], check=True)
            print(f"Pulled from official source: {official}")
