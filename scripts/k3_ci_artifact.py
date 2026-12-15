"""Export or verify the exact images used by the isolated E4 CI stack."""
import argparse
import gzip
import hashlib
import json
import re
import subprocess
from pathlib import Path

SERVICES = ("api", "worker", "web", "db")
PAYLOADS = ("images.tar.gz", "runtime.tar", "compose.images.json")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def image_info(ref):
    image = json.loads(command("docker", "image", "inspect", ref))[0]
    return {key: image[key] for key in ("Id", "Os", "Architecture")}


def existing_image(ref):
    result = subprocess.run(["docker", "image", "inspect", ref], capture_output=True, text=True)
    if result.returncode:
        if "No such image:" in result.stderr:
            return None
        raise SystemExit("Docker failed to inspect the artifact tag")
    image = json.loads(result.stdout)[0]
    return {key: image[key] for key in ("Id", "Os", "Architecture")}


def pack(root, sha):
    if command("git", "rev-parse", "HEAD") != sha or command("git", "status", "--porcelain"):
        raise SystemExit("Pack requires clean checkout at expected SHA")
    root.mkdir(parents=True, exist_ok=False)
    images = {}
    temporary_tags = []
    try:
        for service in SERVICES:
            container = command("docker", "compose", "ps", "--all", "--quiet", service)
            if not container or "\n" in container:
                raise SystemExit(f"Expected exactly one CI container for {service}")
            image_id = command("docker", "inspect", "--format", "{{.Image}}", container)
            tag = f"pt2-k3/{service}:{sha}"
            existing = existing_image(tag)
            if existing is None:
                subprocess.run(["docker", "image", "tag", image_id, tag], check=True)
                temporary_tags.append(tag)
            elif existing["Id"] != image_id:
                raise SystemExit(f"Existing artifact tag points to another image: {tag}")
            images[service] = {"tag": tag, **image_info(image_id)}
        with gzip.open(root / "images.tar.gz", "wb") as output:
            proc = subprocess.Popen(["docker", "image", "save", *(item["tag"] for item in images.values())],
                                    stdout=subprocess.PIPE)
            with proc.stdout:
                for block in iter(lambda: proc.stdout.read(1024 * 1024), b""):
                    output.write(block)
            if proc.wait():
                raise SystemExit("docker image save failed")
        subprocess.run(["git", "archive", "--format=tar", "-o", str(root / "runtime.tar"),
                        sha, "compose.yaml", "docker/nginx.conf", "web"], check=True)
        (root / "compose.images.json").write_text(json.dumps({
            "services": {service: {"image": item["tag"]} for service, item in images.items()}
        }, indent=2) + "\n")
        manifest = {"schema": 1, "commit": sha, "images": images,
                    "sha256": {name: checksum(root / name) for name in PAYLOADS}}
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    finally:
        for tag in temporary_tags:
            subprocess.run(["docker", "image", "rm", tag],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def verify(root, sha, load_images):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest["schema"] != 1 or manifest["commit"] != sha:
        raise SystemExit("Artifact schema or source SHA mismatch")
    if set(manifest["sha256"]) != set(PAYLOADS) or set(manifest["images"]) != set(SERVICES):
        raise SystemExit("Artifact inventory mismatch")
    for name in PAYLOADS:
        if checksum(root / name) != manifest["sha256"][name]:
            raise SystemExit(f"Artifact content digest mismatch: {name}")
    images = manifest["images"]
    for service, item in images.items():
        if item["tag"] != f"pt2-k3/{service}:{sha}":
            raise SystemExit("Artifact image tag mismatch")
    expected = {"services": {service: {"image": item["tag"]} for service, item in images.items()}}
    if json.loads((root / "compose.images.json").read_text()) != expected:
        raise SystemExit("Runtime override mismatch")
    if load_images:
        architecture = command("docker", "info", "--format", "{{.Architecture}}")
        architecture = {"aarch64": "arm64", "x86_64": "amd64"}.get(architecture, architecture)
        for item in images.values():
            if item["Os"] != "linux" or item["Architecture"] != architecture:
                raise SystemExit("Artifact platform does not match the target Docker engine")
            present = existing_image(item["tag"])
            if present is not None and present["Id"] != item["Id"]:
                raise SystemExit("Artifact load would overwrite an existing image tag")
        subprocess.run(["docker", "image", "load", "--input", str(root / "images.tar.gz")], check=True)
        for item in images.values():
            if image_info(item["tag"]) != {key: item[key] for key in ("Id", "Os", "Architecture")}:
                raise SystemExit("Loaded image identity or platform mismatch")
    print(f"Artifact verified for {sha}; docker load={load_images}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("pack", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("sha")
    parser.add_argument("--load", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.sha):
        parser.error("Specify the complete 40-character commit SHA")
    if args.action == "pack":
        if args.load:
            parser.error("--load applies only to verify")
        pack(args.directory.resolve(), args.sha)
    else:
        verify(args.directory.resolve(), args.sha, args.load)


if __name__ == "__main__":
    main()
