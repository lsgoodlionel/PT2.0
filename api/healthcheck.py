"""Container health probe for the active BE business store."""

from urllib.request import urlopen

with urlopen("http://127.0.0.1:8000/api/v1/readiness", timeout=2) as response:
    if response.status != 200:
        raise SystemExit(1)
