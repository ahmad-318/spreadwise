"""Text of each page in a PDF, laid out so that table rows and columns stay readable."""

import textwrap
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pdfplumber
from pdfminer.pdfexceptions import PDFException
from pdfplumber.page import Page as PdfPage
from pdfplumber.utils.exceptions import PdfminerException
from pdfplumber.utils.text import extract_text
from pydantic import BaseModel

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.errors import SpreadWiseError

# Raise this when a change here alters the text, so that saved text is not reused.
PAGE_TEXT_VERSION = "3"

# Points of page width per character. Smaller keeps columns further apart but uses more tokens.
_POINTS_PER_CHARACTER = 5

# Equal characters are copies if they are closer than this share of the character's own width.
# Neighbours such as "11" or "ll" are about one full width apart, however narrow the font.
_COPY_DISTANCE = 0.5
_GRID = 50  # points; only speeds up the search, and suits characters up to 100 points wide

# A character this much smaller than the digit before it is a footnote marker, not a digit.
_MARKER_SIZE = 0.9


class PageTextError(SpreadWiseError):
    """The text of a PDF could not be read."""


class Page(BaseModel):
    """The text of one page.

    Attributes:
        number: Position of the page in the PDF, starting at 1.
        text: Text with table rows on one line and columns kept apart.
    """

    number: int
    text: str


class DocumentText(BaseModel):
    """The text of a whole PDF.

    Attributes:
        pages: Every page, in order.
    """

    pages: list[Page]

    def page(self, number: int) -> Page:
        """Return one page.

        Args:
            number: Position of the page in the PDF, starting at 1.

        Returns:
            The page.

        Raises:
            PageTextError: If there is no such page.
        """
        if not 1 <= number <= len(self.pages):
            raise PageTextError(f"Page {number} must be between 1 and {len(self.pages)}")
        return self.pages[number - 1]


def page_text(pdf: Path, pdf_sha256: str, cache: StepCache) -> tuple[DocumentText, StepResult]:
    """Return the text of every page, reusing saved text for a PDF we have seen before.

    Args:
        pdf: PDF to read.
        pdf_sha256: Checksum of the PDF, which identifies it in the cache.
        cache: Cache for the text.

    Returns:
        The text, and the cached step it came from.

    Raises:
        PageTextError: If the PDF cannot be read.
    """

    def make(output: Path) -> None:
        """Write the text of the PDF as JSON.

        Args:
            output: File to write.
        """
        output.write_text(extract_pages(pdf).model_dump_json(indent=2), encoding="utf-8")

    result = cache.run("page-text", PAGE_TEXT_VERSION, {"pdf": pdf_sha256}, "pages.json", make)
    return DocumentText.model_validate_json(result.path.read_bytes()), result


def extract_pages(pdf: Path) -> DocumentText:
    """Extract the text of every page, without using the cache.

    Args:
        pdf: PDF to read.

    Returns:
        The text of every page.

    Raises:
        PageTextError: If the PDF cannot be read.
    """
    pages = []
    try:
        with pdfplumber.open(pdf) as document:
            for number, page in enumerate(document.pages, start=1):
                pages.append(Page(number=number, text=_tidy(_layout_text(page))))
                page.close()  # frees memory, which matters for reports of 200+ pages
    except (PdfminerException, PDFException) as error:
        raise PageTextError(f"Could not read {pdf}: {error!r}") from error
    return DocumentText(pages=pages)


def _layout_text(page: PdfPage) -> str:
    """Extract the text of one page, using spaces to keep columns apart.

    Args:
        page: Page to read.

    Returns:
        The text, still with blank lines and a left margin.
    """
    return extract_text(
        _separate_markers(_without_copies(page.chars)),
        layout=True,
        x_density=_POINTS_PER_CHARACTER,
        layout_bbox=page.bbox,
        layout_width=page.width,
        layout_height=page.height,
    )


def _without_copies(chars: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop characters drawn again on the same spot.

    Designers sometimes print text twice, for example in white over grey. It looks normal on
    the page, but would be extracted as "TToottaall".

    Args:
        chars: Characters from pdfplumber.

    Returns:
        The characters in their original order, without the later copies.
    """
    kept = []
    seen: dict[tuple[str, int, int], list[tuple[float, float]]] = defaultdict(list)
    for char in chars:
        text, x, y = char["text"], char["x0"], char["top"]
        # In rotated text the width runs down the page, so take the shorter side.
        distance = _COPY_DISTANCE * min(char["x1"] - x, char["bottom"] - y)
        # Look only in neighbouring grid squares: comparing every pair would be slow.
        column, row = int(x // _GRID), int(y // _GRID)
        nearby = (
            position
            for c in (column - 1, column, column + 1)
            for r in (row - 1, row, row + 1)
            for position in seen.get((text, c, r), ())
        )
        if any(abs(x - px) < distance and abs(y - py) < distance for px, py in nearby):
            continue
        seen[text, column, row].append((x, y))
        kept.append(char)
    return kept


def _separate_markers(chars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Put a space between a number and its footnote marker, so 1,224 is not read as 1,2241.

    Args:
        chars: Characters from pdfplumber, in reading order.

    Returns:
        The same characters, with a space added before each marker.
    """
    separated = []
    for index, char in enumerate(chars):
        separated.append(char)
        after = chars[index + 1] if index + 1 < len(chars) else None
        if (
            after is not None
            and char["text"].isdigit()
            and after["text"].isalnum()
            and after["size"] < _MARKER_SIZE * char["size"]
            and abs(after["x0"] - char["x1"]) < char["size"] / 2
            and abs(after["top"] - char["top"]) < char["size"]
        ):
            separated.append({**char, "text": " ", "x0": after["x0"], "x1": after["x0"]})
    return separated


def _tidy(text: str) -> str:
    """Drop blank lines and the shared left margin, but keep the spacing between columns.

    Args:
        text: Text of one page.

    Returns:
        The tidied text.
    """
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return textwrap.dedent("\n".join(lines))
