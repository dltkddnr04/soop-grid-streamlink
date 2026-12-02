# Repository migration record

This project was extracted from the public `integrated-recorder/source.soop` repository. The original plugin tree was `tests/streamlink-grid-poc/`; the scoped CI workflow was `.github/workflows/soop-grid-poc.yml`. `git-filter-repo` moved the plugin tree to this repository root and renamed the workflow to `.github/workflows/ci.yml`.

The filtered history preserves original commit messages, author/committer names and email addresses, and timestamps for retained commits. Commit IDs necessarily changed because unrelated tree content and parent history were removed. `ORIGINAL_COMMIT_MAP.tsv` maps every considered original commit to its filtered commit; all-zero new IDs indicate commits removed as unrelated/empty.

The extracted refs are `main`, `fix/grid-startup-readiness`, and `investigate/cinety-av-startup`. The filtered `main` contains 104 commits and corresponds to source `main` `8becabd8375e3b81a6d9c0625ac2f43ebffaebe4` (filtered `0c7d0f989654cf68e286f2a575e18a54b5a6779d`). The investigation branch contains 105 commits and carries the source checkout’s local diagnostics commit `232684bb523088c493ec4e1fbfc011e008896f52` (filtered `1585e9e75589a788c0992e85252e5e1b1b8f9b77`). The source `fix/grid-startup-readiness` ref had the same tip as main at extraction. The last branch carries a local diagnostics commit that was present in the source checkout at extraction time. The source repository's sole Git tag, `v0.1.0`, points to the separate Go adapter history and is not part of this Streamlink plugin history. The source repository currently has no GitHub Releases or release assets to migrate.

The source repository's history is not rewritten. The destination is the public personal repository [`dltkddnr04/soop-grid-streamlink`](https://github.com/dltkddnr04/soop-grid-streamlink), which is the Canonical Repository for current plugin development, releases, and distribution. The project retains its provenance as an Integrated Recorder ecosystem project; `integrated-recorder/source.soop` remains the origin of this code and history.

The plugin is licensed `AGPL-3.0-only`; the original license file is retained.
