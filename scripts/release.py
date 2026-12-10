"""Build the stable release manifest or publish a new draft after verifying every GitHub digest."""

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import quote

REPO = "ztzpro/LoopKite"
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "release-manifest.json"


def check(condition, problem):
    if not condition:
        raise ValueError(problem)


def version(tag):
    check(
        re.fullmatch(r"v(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", tag),
        "Expected stable tag vX.Y.Z",
    )
    parts = tuple(map(int, tag[1:].split(".")))
    check(max(parts) <= 65535, "Version outside Windows range")
    return parts


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def assets(directory, tag):
    version(tag)
    paths = {
        "updater": directory / "updater-x64.exe",
        "portable": directory / f"LoopKite-{tag}-Portable-x64.zip",
        "installer": directory / f"LoopKite-{tag}-Setup-x64.exe",
    }
    for kind, path in paths.items():
        check(path.is_file() and not path.is_symlink(), f"Missing asset: {path.name}")
        check(
            0 < path.stat().st_size <= (16 if kind == "updater" else 256) * 1024 * 1024,
            f"Invalid size: {path.name}",
        )
    with zipfile.ZipFile(paths["portable"]) as z:
        check(
            z.read("LoopKite/version.txt") == tag[1:].encode("ascii"), "Portable version mismatch"
        )
        check(z.read("LoopKite/portable.flag") == b"portable", "Missing portable marker")
        check(z.testzip() is None, "Corrupt portable ZIP")
    return paths


def verify_upload(path, info):
    expected = digest(path)
    check(
        info.get("state") == "uploaded"
        and info.get("name") == path.name
        and info.get("size") == path.stat().st_size
        and info.get("digest") == f"sha256:{expected}",
        f"GitHub metadata or SHA-256 mismatch: {path.name}",
    )
    return {"filename": path.name, "size": info["size"], "sha256": info["digest"][7:]}


def manifest(paths, tag, notes, uploads=None):
    result = {"protocol": 1, "version": tag[1:], "tag": tag, "changelog": notes[:16000]}
    for key, path in paths.items():
        if uploads is None:
            result[key] = {
                "filename": path.name,
                "size": path.stat().st_size,
                "sha256": digest(path),
            }
        else:
            result[key] = verify_upload(path, uploads[key])
    return result


def save(directory, data):
    output = directory / MANIFEST
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    check(len(encoded) <= 128 * 1024, "Manifest too large")
    output.write_bytes(encoded)
    return output


def github(method, route, *, body=None, file=None):
    host = "uploads.github.com" if file else "api.github.com"
    request = http.client.HTTPSConnection(host, timeout=180)
    headers = {
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "User-Agent": "LoopKite-Release/1",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload = None
    if file:
        payload = file.read_bytes()
        headers["Content-Type"] = (
            "application/json" if file.suffix == ".json" else "application/octet-stream"
        )
        route += f"?name={quote(file.name, safe='')}"
    elif body is not None:
        payload = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        request.request(method, f"/repos/{REPO}/{route}", payload, headers)
        response = request.getresponse()
        raw = response.read()
        if response.status == 404 and route == "releases/latest":
            return None
        check(response.status in (200, 201), f"GitHub {method} {route}: HTTP {response.status}")
        return json.loads(raw)
    finally:
        request.close()


def publish(directory, tag, paths, api=github):
    latest = api("GET", "releases/latest")
    if latest:
        check(
            version(latest["tag_name"]) < version(tag),
            "Refusing to replace latest with an older release",
        )
    for record in api("GET", "releases?per_page=100"):
        check(record["tag_name"] != tag, "Release or draft exists; review manually, no overwrite")
    draft = api(
        "POST",
        "releases",
        body={
            "tag_name": tag,
            "name": "LoopKite " + tag,
            "draft": True,
            "prerelease": False,
            "generate_release_notes": True,
        },
    )
    check(draft["draft"] and draft["tag_name"] == tag, "Not our draft")
    route = f"releases/{int(draft['id'])}"
    print(f"Created draft {draft['id']}; failures leave it unpublished.", flush=True)
    uploaded = {}
    for key, path in paths.items():
        uploaded[key] = api("POST", route + "/assets", file=path)
        verify_upload(path, uploaded[key])
    output = save(directory, manifest(paths, tag, draft.get("body") or "", uploaded))
    verify_upload(output, api("POST", route + "/assets", file=output))
    remote = api("GET", route)
    check(
        remote["draft"] and remote["tag_name"] == tag and len(remote["assets"]) == 4,
        "Unexpected release state",
    )
    entries = {a["name"]: a for a in remote["assets"]}
    for path in [*paths.values(), output]:
        verify_upload(path, entries[path.name])
    published = api("PATCH", route, body={"draft": False, "make_latest": "true"})
    check(not published["draft"] and published["tag_name"] == tag, "Release not published")
    print(published["html_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "dist")
    parser.add_argument("--tag")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    tag = (
        "v"
        + tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    )
    check(args.tag is None or tag == args.tag, "Git tag does not match project version")
    paths = assets(args.directory, tag)
    if args.publish:
        check(
            os.getenv("GITHUB_ACTIONS") == "true"
            and os.getenv("GITHUB_EVENT_NAME") == "push"
            and os.getenv("GITHUB_REPOSITORY") == REPO
            and os.getenv("GITHUB_REF") == "refs/tags/" + tag
            and args.tag == tag,
            "Publish requires a matching tag push in the canonical repository",
        )
        publish(args.directory, tag, paths)
    else:
        print(save(args.directory, manifest(paths, tag, "")))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        sys.exit(f"Release failed: {exc}")
