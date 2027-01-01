"""Tests for page text, using small PDFs written by the tests themselves."""

from pathlib import Path

import pytest

from spreadwise.core.cache import StepCache, file_sha256
from spreadwise.core.pages import (
    DocumentText,
    Page,
    PageTextError,
    _without_copies,
    extract_pages,
    page_text,
)

Items = list[tuple[float, float, str] | tuple[float, float, str, int]]


def write_pdf(path: Path, pages: list[Items]) -> None:
    """Write a small PDF.

    Args:
        path: File to write.
        pages: The items on each page, as (x, y, text) or (x, y, text, font size).
    """
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids "
        f"[{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, items in enumerate(pages):
        content = "".join(
            f"BT /F1 {size[0] if size else 10} Tf {x} {y} Td ({text}) Tj ET\n"
            for x, y, text, *size in items
        )
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {5 + 2 * index} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}endstream")

    data = "%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n"
    table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    data += f"xref\n0 {size}\n0000000000 65535 f \n{table}"
    data += f"trailer << /Size {size} /Root 1 0 R >>\nstartxref\n{data.index('xref')}\n%%EOF"
    path.write_bytes(data.encode("ascii"))


# Drawn column by column, as many reports do.
BALANCE_SHEET: Items = [
    (50, 700, "Total current assets"),
    (50, 650, "Total assets"),
    (300, 700, "98.9"),
    (300, 650, "272.2"),
    (400, 700, "130.7"),
    (400, 650, "364.8"),
]


def test_each_table_row_becomes_one_line_with_separate_columns(tmp_path: Path) -> None:
    """Rows are rebuilt from positions, even when the PDF draws the table by column."""
    pdf = tmp_path / "report.pdf"
    write_pdf(pdf, [[(50, 700, "Cover")], BALANCE_SHEET])

    pages = extract_pages(pdf).pages

    assert [page.number for page in pages] == [1, 2]
    rows = pages[1].text.splitlines()
    assert [row.split("  ")[0] for row in rows] == ["Total current assets", "Total assets"]
    assert [row.split()[-2:] for row in rows] == [["98.9", "130.7"], ["272.2", "364.8"]]
    assert "272.2  " in rows[1]


def test_text_drawn_twice_is_read_once(tmp_path: Path) -> None:
    """A copy is dropped, but the same number in another column is kept."""
    pdf = tmp_path / "report.pdf"
    write_pdf(pdf, [[(50, 700, "Total 1,122"), (300, 700, "1,122"), (50.2, 700, "Total 1,122")]])

    assert extract_pages(pdf).pages[0].text.split() == ["Total", "1,122", "1,122"]


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (0.8, "l"),  # a shadow copy
        (1.5, "ll"),  # two letters set tightly; "l" is 2.2 points wide here
    ],
)
def test_copies_are_told_apart_from_double_letters(
    tmp_path: Path, offset: float, expected: str
) -> None:
    """The limit is half the width of the letter."""
    pdf = tmp_path / "report.pdf"
    write_pdf(pdf, [[(50, 700, "l"), (50 + offset, 700, "l")]])

    assert extract_pages(pdf).pages[0].text == expected


def test_double_letters_in_rotated_text_are_kept() -> None:
    """The limit uses the direction in which the text runs."""
    # Rotated text runs down the page: each "l" is 10 points across but only 2.2 down.
    first = {"text": "l", "x0": 50.0, "x1": 60.0, "top": 100.0, "bottom": 102.2, "size": 10.0}
    second = {**first, "top": 102.2, "bottom": 104.4}

    assert _without_copies([first, second, first]) == [first, second]


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (6, ["1,224", "1", "3,456"]),
        (8, ["1,224", "1", "3,456"]),
        (10, ["1,2241", "3,456"]),  # the same size, so it is another digit
    ],
)
def test_a_footnote_marker_does_not_become_part_of_a_number(
    tmp_path: Path, size: int, expected: list[str]
) -> None:
    """A smaller digit after a number is a marker; one of the same size is a digit."""
    pdf = tmp_path / "report.pdf"
    # "1,224" in 10-point Helvetica is 25 points wide, so the marker touches it. It is raised,
    # so that its top lines up with the number.
    marker = (75, 710 - size, "1", size)
    write_pdf(pdf, [[(50, 700, "1,224"), marker, (300, 700, "3,456")]])

    assert extract_pages(pdf).pages[0].text.split() == expected


def test_text_is_reused_for_the_same_pdf_under_another_name(tmp_path: Path) -> None:
    """The cache looks at the content of the PDF, not its name."""
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    for path in (first, second):
        write_pdf(path, [BALANCE_SHEET])
    cache = StepCache(tmp_path / "cache")

    text, made = page_text(first, file_sha256(first), cache)
    same_text, reused = page_text(second, file_sha256(second), cache)

    assert (made.reused, reused.reused) == (False, True)
    assert same_text == text


def test_a_file_that_is_not_a_pdf_gives_a_clear_error(tmp_path: Path) -> None:
    """Errors from the PDF library are turned into our own."""
    path = tmp_path / "report.pdf"
    path.write_text("not a pdf")

    with pytest.raises(PageTextError, match="Could not read"):
        extract_pages(path)


@pytest.mark.parametrize("number", [0, 2])
def test_a_page_that_does_not_exist_is_an_error(number: int) -> None:
    """Page 0 must not give the last page, as Python's list positions would."""
    document = DocumentText(pages=[Page(number=1, text="only page")])
    assert document.page(1).text == "only page"
    with pytest.raises(PageTextError, match="between 1 and 1"):
        document.page(number)
