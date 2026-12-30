# Decisions

Short records of choices that are not obvious from the code. Newest first.

## 2026-12-30: Keep one connection open to filings.xbrl.org

New secure connections to the site often time out, even when the site is up. We do not know why yet. The client reuses one connection, waits between retries, and never downloads a file it already has.

## 2026-12-30: Commit checksums, not reports

`data/manifest.json` records which filings we use and the checksum of each file. Others can download the same data and detect any change, without us republishing company reports.

## 2026-12-30: Run linters from the project environment

Pre-commit calls Ruff and mypy through `uv run`, so `uv.lock` is the only place their versions are set. The usual approach pins them a second time in the pre-commit file, where they can drift apart.
