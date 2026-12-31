"""Print a tagged HTML report to PDF.

The product will receive PDFs, so the benchmark uses them too. Printing also removes the
machine-readable tags, which would otherwise give the model the answers.
"""

import asyncio
from importlib import metadata, resources
from pathlib import Path

import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Route, async_playwright
from pydantic import BaseModel, Field

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.errors import SpreadWiseError

# Raise this when a change here or in print_layout.js alters the PDF, so that saved PDFs
# are not reused.
RENDER_VERSION = "1"
RENDER_TIMEOUT = 180.0  # seconds


class RenderError(SpreadWiseError):
    """A report could not be printed to PDF."""


class _Layout(BaseModel):
    """What print_layout.js returns."""

    valid: bool
    pages: int
    failed_fonts: int = Field(alias="failedFonts")


def report_pdf(report: Path, report_sha256: str, cache: StepCache) -> StepResult:
    """Return the report as a PDF, reusing the saved one if nothing has changed."""
    # Each Playwright version comes with its own Chromium, which can lay out pages differently.
    inputs = {"report": report_sha256, "playwright": metadata.version("playwright")}
    return cache.run(
        "render", RENDER_VERSION, inputs, "report.pdf", lambda output: render_pdf(report, output)
    )


def render_pdf(report: Path, output: Path) -> None:
    try:
        layout = asyncio.run(_print(report, output))
    except TimeoutError as error:
        raise RenderError(f"Printing {report} took over {RENDER_TIMEOUT:.0f} seconds") from error
    except PlaywrightError as error:
        if "Executable doesn't exist" in error.message:
            raise RenderError("Chromium is not installed. Run: make setup") from error
        raise RenderError(f"Could not print {report}: {error.message}") from error
    _check_page_count(report, output, layout.pages)


async def _print(report: Path, output: Path) -> _Layout:
    prepare = resources.files("spreadwise.data").joinpath("print_layout.js").read_text("utf-8")
    url = report.resolve().as_uri()

    async def allow_only_the_report(route: Route) -> None:
        if route.request.url == url:
            await route.continue_()
        else:
            await route.abort()

    # The timer starts after Playwright does. If time ran out while Playwright was starting,
    # its process would be left running.
    async with (
        async_playwright() as playwright,
        asyncio.timeout(RENDER_TIMEOUT),
        await playwright.chromium.launch(chromium_sandbox=True) as browser,
    ):
        # The report's own scripts stay off. Playwright can still run ours.
        context = await browser.new_context(java_script_enabled=False, offline=True)
        await context.route("**/*", allow_only_the_report)
        page = await context.new_page()
        await page.goto(url)
        layout = _Layout.model_validate(await page.evaluate(prepare))
        if not layout.valid:
            raise RenderError(f"{report} is not valid XHTML")
        if layout.failed_fonts:
            raise RenderError(f"{layout.failed_fonts} fonts in {report} could not be loaded")
        await page.pdf(path=output, prefer_css_page_size=True, print_background=True)
    return layout


def _check_page_count(report: Path, output: Path, expected: int) -> None:
    """Catch pages that were split or lost. Reports that do not mark their pages have no count."""
    try:
        with pdfplumber.open(output) as pdf:
            printed = len(pdf.pages)
    except PdfminerException as error:
        raise RenderError(f"Chromium did not produce a readable PDF for {report}") from error
    if expected not in (0, printed):
        raise RenderError(f"{report} has {expected} pages, but the PDF has {printed}")
