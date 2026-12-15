# SPDX-License-Identifier: AGPL-3.0-only
"""Publish only the checked-out, validated tag using GitHub Actions."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def gh(*args):
    return subprocess.check_output(["gh", *args])


def prepare(tag):
    import tomllib

    number = r"(?:0|[1-9][0-9]*)"
    require(re.fullmatch(rf"v{number}\.{number}\.{number}", tag), "invalid version tag")
    version = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
    require(tag == "v" + version, "tag and package version differ")
    notes = Path("releases", tag + ".md").read_text(encoding="utf8").strip()
    require(notes, "empty release notes")
    files = {name: Path("dist", name).read_bytes() for name in ("soop_grid.py", "SHA256SUMS")}
    digest = hashlib.sha256(files["soop_grid.py"]).hexdigest()
    require(files["SHA256SUMS"] == f"{digest}  soop_grid.py\n".encode(), "invalid manifest")
    return files, f"{notes}\n\nSHA-256 (soop_grid.py)\n\n`{digest}`"


def publish(tag, files, notes):
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(
        os.environ.get("GITHUB_ACTIONS") == "true" and os.environ["GITHUB_REF"] == "refs/tags/" + tag,
        "not a tag run",
    )
    api = f"repos/{repo}"
    title = "SOOP Native Grid " + tag

    def check_refs():
        for ref in ("main", tag):
            require(json.loads(gh("api", f"{api}/commits/{ref}"))["sha"] == sha, "remote ref changed")

    check_refs()
    pages = json.loads(gh("api", "--paginate", "--slurp", f"{api}/releases?per_page=100"))
    matches = [r for page in pages for r in page if r["tag_name"] == tag]
    require(len(matches) <= 1, "ambiguous release")
    if matches:
        draft = matches[0]
        require(
            draft["draft"]
            and draft["name"] == title
            and draft["target_commitish"] == sha
            and draft["body"] == notes,
            "existing or unrelated release",
        )
    else:
        draft = json.loads(
            gh(
                "api",
                f"{api}/releases",
                "-f",
                f"tag_name={tag}",
                "-f",
                f"name={title}",
                "-f",
                f"target_commitish={sha}",
                "-f",
                f"body={notes}",
                "-F",
                "draft=true",
                "-F",
                "prerelease=false",
            )
        )
    endpoint = f"{api}/releases/{draft['id']}"
    require(draft["draft"], "not a draft")
    for asset in draft["assets"]:
        require(asset["name"] in files, "unexpected draft asset")
    for asset in draft["assets"]:
        gh("api", "-X", "DELETE", f"{api}/releases/assets/{asset['id']}")
    for name in files:
        gh("release", "upload", tag, f"dist/{name}", "--repo", repo)
    staged = json.loads(gh("api", endpoint))
    require(
        staged["draft"]
        and not staged["prerelease"]
        and staged["tag_name"] == tag
        and staged["body"] == notes,
        "draft changed",
    )
    require(sorted(a["name"] for a in staged["assets"]) == sorted(files), "incomplete asset set")
    for asset in staged["assets"]:
        data = gh("api", "-H", "Accept: application/octet-stream", f"{api}/releases/assets/{asset['id']}")
        require(asset["state"] == "uploaded" and data == files[asset["name"]], "asset mismatch")
    check_refs()
    result = json.loads(gh("api", "-X", "PATCH", endpoint, "-F", "draft=false", "-F", "prerelease=false"))
    require(not result["draft"] and not result["prerelease"], "publication failed")
    print(result["html_url"])


if __name__ == "__main__":
    tag = os.environ["GITHUB_REF_NAME"]
    files, notes = prepare(tag)
    if sys.argv[1:] == ["--publish"]:
        publish(tag, files, notes)
