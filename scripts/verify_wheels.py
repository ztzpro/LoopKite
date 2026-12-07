"""Inspect the current workspace's built distributions without importing the source tree."""

import argparse
import configparser
import hashlib
import re
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def inspect_wheels(directory):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    packages = {}
    for file in sorted((ROOT / "packages").glob("loopkite-*/pyproject.toml")):
        package = tomllib.loads(file.read_text(encoding="utf-8"))["project"]
        packages[package["name"]] = package
    check(len(packages) == 9, "expected nine workspace distributions")
    digests = {}
    for name, package in packages.items():
        module = name.replace("-", "_")
        wheels = list(directory.glob(f"{module}-{version}-*.whl"))
        check(len(wheels) == 1, f"expected exactly one {name} {version} wheel")
        wheel = wheels[0]
        with zipfile.ZipFile(wheel) as archive:
            check(archive.testzip() is None, f"damaged wheel: {name}")
            files = set(archive.namelist())
            prefix = f"{module}-{version}.dist-info/"
            meta = BytesParser().parsebytes(archive.read(prefix + "METADATA"))
            check((meta["Name"], meta["Version"]) == (name, version), f"wrong metadata for {name}")
            check(package["version"] == version, f"mismatched project version: {name}")
            required = set()
            for dep in meta.get_all("Requires-Dist", []):
                dep = re.sub(r"\s+", "", dep)
                if dep.startswith("loopkite-"):
                    required.add(dep)
                    check(dep.endswith("==" + version), f"mismatched dependency: {dep}")
            check(
                required == {s for s in package["dependencies"] if s.startswith("loopkite-")},
                f"dependency drift: {name}",
            )
            resources = {f"{module}/__init__.py"}
            if name == "loopkite-web":
                resources.update(
                    f"{module}/static/{item}"
                    for item in (
                        "index.html",
                        "console.js",
                        "console.css",
                        "tools.js",
                        "tools.css",
                        "updates.js",
                        "updates.css",
                    )
                )
            if name == "loopkite-medical":
                resources.add("loopkite_medical/review.md")
            check(resources <= files, f"missing {resources - files}")
            groups = dict(package.get("entry-points", {}))
            if "scripts" in package:
                groups["console_scripts"] = package["scripts"]
            if groups:
                parser = configparser.ConfigParser()
                parser.read_string(archive.read(prefix + "entry_points.txt").decode())
                for group, entries in groups.items():
                    check(dict(parser[group]) == entries, f"entry point drift: {name}/{group}")
        with wheel.open("rb") as binary:
            digests[wheel.name] = hashlib.file_digest(binary, "sha256").hexdigest()
    return digests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    for name, digest in inspect_wheels(args.directory).items():
        print(digest, name, sep="  ")


if __name__ == "__main__":
    main()
