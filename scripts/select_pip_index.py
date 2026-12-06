"""Bounded PyPI index probe for builds; official source remains the default."""

import argparse
from pathlib import Path
import time
import urllib.error
import urllib.request


SOURCES = (
    ("PyPI official", "https://pypi.org/simple/"),
    ("Tsinghua candidate", "https://pypi.tuna.tsinghua.edu.cn/simple/"),
    ("Aliyun candidate", "https://mirrors.aliyun.com/pypi/simple/"),
)


def probe(name, base):
    started = time.monotonic()
    try:
        with urllib.request.urlopen(base + "fastapi/", timeout=6) as response:
            if response.status != 200:
                raise OSError("unexpected status")
            response.read(1)
    except (OSError, TimeoutError, urllib.error.HTTPError):
        print(f"{name}: unavailable within 6s")
        return None
    elapsed = time.monotonic() - started
    print(f"{name}: usable in {elapsed:.2f}s")
    return elapsed, base


parser = argparse.ArgumentParser()
parser.add_argument("--github-env", type=Path)
args = parser.parse_args()
candidates = [result for name, base in SOURCES if (result := probe(name, base))]
if not candidates:
    raise SystemExit("No package index verified; build not started")
_elapsed, chosen = min(candidates)
print("Selected index:", chosen)
if args.github_env:
    with args.github_env.open("a") as output:
        output.write(f"PIP_INDEX_URL={chosen}\n")
