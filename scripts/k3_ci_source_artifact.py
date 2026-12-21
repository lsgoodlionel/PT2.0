"""Build and check the E4 source artifact without exporting upstream images."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tarfile

from k3_ci_artifact import SERVICES, checksum, command, image_info

RUNTIME = ("api", "web", "compose.yaml", ".dockerignore", "docker/api.Dockerfile",
           "docker/nginx.conf", "docs/k3-default-web-assets.json", "docs/third-party-web",
           "docs/e4-revocation-runbook.md", "docker/api.e4-alert.Dockerfile",
           "docker/compose.e4-alert.yaml", "docker/nginx.e4-alert.conf",
           "docs/e4-admin-alert-runbook.md", "docs/e4-admin-alert-inputs.json",
           "docs/e4-alert-resource-gate.json", "handoff/e4-admin-alert-files.json",
           "handoff/e4-admin-alert-transport-files.json", "handoff/e4-admin-alert.json",
           "handoff/e4-admin-alert.md")
UPSTREAM = {"python": "python:3.12-alpine", "nginx": "nginx:1.27-alpine",
            "postgres": "postgres:16-alpine"}


def pins():
    result = {}
    for name, tag in UPSTREAM.items():
        image = json.loads(command("docker", "image", "inspect", tag))[0]
        refs = [ref for ref in image.get("RepoDigests", [])
                if ref.startswith((name+"@", "docker.io/library/"+name+"@"))]
        if len(refs) != 1:
            raise SystemExit(f"Missing or ambiguous upstream digest for {name}")
        result[name] = {"reference": "docker.io/library/"+name+"@"+refs[0].split("@")[1],
                        "id": image["Id"]}
    return result


def pack(root, sha):
    if command("git", "rev-parse", "HEAD") != sha or command("git", "status", "--porcelain"):
        raise SystemExit("Source package requires a clean checkout at the expected SHA")
    root.mkdir(parents=True, exist_ok=False)
    tested = {}
    for service in SERVICES:
        container = command("docker", "compose", "ps", "--all", "--quiet", service)
        if not container or "\n" in container:
            raise SystemExit(f"Expected one CI container for {service}")
        image_id = command("docker", "inspect", "--format", "{{.Image}}", container)
        tested[service] = image_info(image_id)
    upstream = pins()
    for service, name in (("web", "nginx"), ("db", "postgres")):
        if tested[service]["Id"] != upstream[name]["id"]:
            raise SystemExit(f"Upstream pin does not match the tested {service} image")
    payload = root / "runtime-source.tar"
    subprocess.run(["git", "archive", "--format=tar", "-o", str(payload), sha, *RUNTIME], check=True)
    manifest = {"schema": 1, "kind": "runtime_source_and_image_references", "commit": sha,
                "payload_sha256": checksum(payload), "upstream": upstream, "tested_images": tested}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def verify(root, sha):
    manifest = json.loads((root / "manifest.json").read_text())
    if (manifest["schema"] != 1 or manifest["kind"] != "runtime_source_and_image_references"
            or manifest["commit"] != sha or set(manifest["tested_images"]) != set(SERVICES)
            or set(manifest["upstream"]) != set(UPSTREAM)):
        raise SystemExit("Source artifact manifest mismatch")
    payload = root / "runtime-source.tar"
    if checksum(payload) != manifest["payload_sha256"]:
        raise SystemExit("Source artifact SHA-256 mismatch")
    for name, entry in manifest["upstream"].items():
        if not re.fullmatch(r"docker\.io/library/"+name+r"@sha256:[0-9a-f]{64}", entry["reference"]):
            raise SystemExit("Artifact upstream reference is not pinned")
    expected = command("git", "ls-tree", "-r", "--name-only", sha, "--", *RUNTIME).splitlines()
    with tarfile.open(payload) as archive:
        files = sorted(item.name for item in archive.getmembers() if item.isfile())
        if files != sorted(expected) or any(not item.isfile() and not item.isdir() for item in archive.getmembers()):
            raise SystemExit("Source archive path inventory differs from the reviewed checkout")
        for name in files:
            checked = subprocess.check_output(["git", "show", f"{sha}:{name}"])
            if archive.extractfile(name).read() != checked:
                raise SystemExit(f"Source archive bytes differ from commit: {name}")
    print(f"Retrieved source and image-reference artifact verified: {sha}")


parser = argparse.ArgumentParser()
parser.add_argument("action", choices=("pack", "verify"))
parser.add_argument("directory", type=Path)
parser.add_argument("sha")
args = parser.parse_args()
if not re.fullmatch(r"[0-9a-f]{40}", args.sha):
    parser.error("Specify the complete commit SHA")
{"pack": pack, "verify": verify}[args.action](args.directory.resolve(), args.sha)
