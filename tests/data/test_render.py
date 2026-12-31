"""Tests for printing reports to PDF.

They use the real Chromium that Playwright installs, but no network.
"""

import asyncio
from pathlib import Path
from typing import Any

import pdfplumber
import pytest

from spreadwise.core.pages import extract_pages
from spreadwise.data import render
from spreadwise.data.render import RenderError, render_pdf

# Two wide pages in an absolutely positioned container, with a hidden block of tags.
REPORT = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title></title><style>
  .pf { position: relative; width: 1200px; height: 800px }
  .last { position: absolute; top: 100px; left: 1100px }
</style></head>
<body>
  <div style="display:none">ifrs-full:Revenue</div>
  <div id="page-container" style="position:absolute">
    <div id="pf1" class="pf">First<span class="last">112,347</span></div>
    <div id="pf2" class="pf">Second</div>
  </div>
  <div class="loading-indicator"></div>
  <script>document.body.append("script ran")</script>
</body></html>"""

BROKEN_FONT = "@font-face { font-family: broken; src: url(data:font/woff;base64,AAAA) }"


def write(folder: Path, html: str) -> Path:
    """Save a report.

    Args:
        folder: Folder to save it in.
        html: Content of the report.

    Returns:
        The path of the report.
    """
    report = folder / "report.xhtml"
    report.write_text(html, encoding="utf-8")
    return report


def test_wide_pages_are_printed_in_full_and_without_tags(tmp_path: Path) -> None:
    """The right-hand column survives, and hidden tags and scripts leave no trace."""
    pdf = tmp_path / "report.pdf"

    render_pdf(write(tmp_path, REPORT), pdf)

    first, second = (page.text for page in extract_pages(pdf).pages)
    assert "First" in first
    assert "112,347" in first
    assert second == "Second"  # so no tags, and the report's own script did not run


def test_a_report_cannot_load_other_local_files(tmp_path: Path) -> None:
    """A report that points to a file next to it does not get its content."""
    (tmp_path / "secret.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="50">'
        '<text y="20">secret</text></svg>'
    )
    report = write(tmp_path, REPORT.replace("Second", '<img alt="" src="secret.svg"/>Second'))

    render_pdf(report, tmp_path / "report.pdf")

    with pdfplumber.open(tmp_path / "report.pdf") as pdf:
        assert "secret" not in (pdf.pages[1].extract_text() or "")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("</span>", "", "not valid XHTML"),
        ("</style>", f"{BROKEN_FONT}</style>", "1 fonts"),
    ],
)
def test_a_report_that_would_print_wrongly_is_an_error(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    """Broken XHTML and broken fonts stop the run instead of giving a bad PDF."""
    report = write(tmp_path, REPORT.replace(old, new))

    with pytest.raises(RenderError, match=message):
        render_pdf(report, tmp_path / "report.pdf")


def test_a_slow_report_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Running out of time gives a clear error and leaves no process behind."""
    processes = []
    start = asyncio.create_subprocess_exec

    async def start_and_record(*args: Any, **options: Any) -> asyncio.subprocess.Process:  # noqa: ANN401
        process = await start(*args, **options)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_and_record)
    monkeypatch.setattr(render, "RENDER_TIMEOUT", 0.01)

    with pytest.raises(RenderError, match="took over"):
        render_pdf(write(tmp_path, REPORT), tmp_path / "report.pdf")

    # Playwright runs in a separate process, which must not be left behind.
    assert [process.returncode is not None for process in processes] == [True]


def test_missing_chromium_tells_you_how_to_install_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error includes the command that fixes the problem."""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "empty"))

    with pytest.raises(RenderError, match="make setup"):
        render_pdf(write(tmp_path, REPORT), tmp_path / "report.pdf")
