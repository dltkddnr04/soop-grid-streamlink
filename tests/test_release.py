# SPDX-License-Identifier: AGPL-3.0-only
import json
import pytest
from tools import release


@pytest.mark.parametrize("case", ["published", "partial", "corrupt", "moved", "ok"])
def test_only_complete_verified_draft_can_be_published(monkeypatch, case):
    tag = "v0.1.0"
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/plugin")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/" + tag)
    monkeypatch.setattr(release.subprocess, "check_output", lambda *args, **kwargs: "abc")
    files = {"soop_grid.py": b"plugin", "SHA256SUMS": b"manifest"}
    draft = dict(
        id=1,
        tag_name=tag,
        target_commitish="abc",
        name="SOOP Native Grid " + tag,
        draft=case != "published",
        prerelease=False,
        body="notes",
        assets=[],
    )
    published = []

    def fake(*args):
        if args[0] == "release":
            name = args[3].split("/")[-1]
            if case != "partial" or name != "SHA256SUMS":
                draft["assets"].append(dict(id=name, name=name, state="uploaded"))
            return b""
        if "--paginate" in args:
            return json.dumps([[draft]] if case == "published" else [[]])
        if "/commits/" in args[-1]:
            return json.dumps({"sha": "xyz" if case == "moved" and draft["assets"] else "abc"})
        if "-H" in args:
            return b"bad" if case == "corrupt" else files[args[-1].split("/")[-1]]
        if "PATCH" in args:
            published.append(tag)
            return json.dumps(dict(draft=False, prerelease=False, html_url="url"))
        return json.dumps(draft)

    monkeypatch.setattr(release, "gh", fake)
    if case == "ok":
        release.publish(tag, files, "notes")
        assert published == [tag]
    else:
        with pytest.raises(SystemExit):
            release.publish(tag, files, "notes")
        assert not published
