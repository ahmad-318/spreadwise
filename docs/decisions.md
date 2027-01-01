# Decisions

Short records of choices that are not obvious from the code. Newest first.

## 2027-01-01: Use Ollama for local development

It offers the OpenAI-style chat API, enforces JSON schemas and needs no Python dependency. It is for development only: the final comparison runs every self-hosted model on the same GPU and serving software.

## 2027-01-01: Detect prompts that the host cut

When a prompt is longer than its context, Ollama drops the middle and answers normally, without an error. In our test it read 1,027 tokens of a four-page prompt. We count words, groups of three digits and punctuation, which tokenizers do not join, so a prompt has at least that many tokens. If the host reports fewer, the run fails. On the 19 prompts we measured, whole ones had at most 0.88 pieces per token and cut ones at least 1.08. A prompt that is only slightly too long could still be missed.

## 2027-01-01: Use the whole request as the cache key for replies

The key covers the host, model, prompt, pages, schema and settings. Changing any of them asks the model again, without a version number that someone must remember to raise. Checks and number conversion run every time, so improving them costs no model calls.

## 2027-01-01: Let the model quote the line before the amount

The model writes the quote first, so it must find the right line before it copies a number. Code then checks that the quote is on the page and that it holds the whole amount with its sign, so a loss cannot turn into a profit unnoticed. Failed checks are shown, not repaired.

## 2027-01-01: Refuse numbers that are not in English notation

Dutch reports write 1.250,4 for 1,250.4. Guessing the notation could give a value that is wrong by a factor of 1,000, so other notations are an error until we support those languages. "1.250" fits both notations and is refused too.

## 2026-12-31: Leave unclear answers out of the score

If a figure is not tagged, or its tags disagree, the answer key says `ambiguous` and gives the reason. A missing tag does not prove that the figure is missing from the report: the company may have used a different or custom tag. Only a person can confirm that a figure is absent.

## 2026-12-31: Take the financial year from the end date of the facts

The website sometimes lists the wrong year, and Kendrion tags its 2025 figures as starting on 31 December 2024. We use the latest full year among the figures we extract, so that an unrelated fact cannot change it, allow it to be 350 to 380 days long, and use that same year for every figure.

## 2026-12-31: Print reports with Playwright's Chromium

We first used the Chrome installed on each machine. It updates itself, so two people could get different PDFs from the same report. Playwright installs its own Chromium, and `uv.lock` fixes the version. That version is part of the cache key, so upgrading Playwright prints every report again.

We also tried WeasyPrint on both development reports. It needs separate system libraries, was slower, and moved a table total away from its label on one page.

## 2026-12-31: Load every font before printing

Chromium loads a font only when text using it is on screen. Printing straight away used a substitute font for most of the text, which changed the spacing and added stray characters. We load all fonts first, and fail if one cannot be loaded.

## 2026-12-31: Remove characters that are drawn twice

Some designs print the same text twice on the same spot, which gives "TToottaall". pdfplumber's own filter was slow on our reports and removed a few characters that had no copy, so we use a small, stricter one. A character is a copy only if it overlaps at least half of an equal one. We first used a share of the font size, but narrow fonts set real double letters almost that close together.

## 2026-12-31: Separate footnote markers from numbers

Kendrion prints small footnote numbers directly after some amounts, so 504,645 with footnote 1 was read as 504,6451. We add a space when a character less than 0.9 times the size follows a digit. Markers in our reports were 0.75 to 0.8 times the size.

## 2026-12-30: Give each report page its own paper size

Printing a report with default settings used Letter paper and cut off the right-hand side of wide pages, including prior-year figures. A small script now sets the paper size from the page itself. We compare the number of printed pages with the number in the report, and fail if they differ.

## 2026-12-30: Use pdfplumber for page text

On our first two reports it kept each table row on one line with its columns apart. pypdfium2 was much faster but joined rows together, and pypdf's layout mode returned no text for the pages we tried. pdfplumber takes 10 to 15 seconds per report, which is acceptable because the result is saved.

## 2026-12-30: Keep one connection open to filings.xbrl.org

New secure connections to the site often time out, even when the site is up. We do not know why yet. The client reuses one connection, waits between retries, and never downloads a file it already has.

## 2026-12-30: Commit checksums, not reports

`data/manifest.json` records which filings we use and the checksum of each file. Others can download the same data and detect any change, without us republishing company reports.

## 2026-12-30: Run linters from the project environment

Pre-commit calls Ruff and mypy through `uv run`, so `uv.lock` is the only place their versions are set. The usual approach pins them a second time in the pre-commit file, where they can drift apart.
