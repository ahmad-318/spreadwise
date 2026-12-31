"""Tests for the step cache."""

from collections.abc import Callable
from pathlib import Path

import pytest

from spreadwise.core.cache import StepCache, StepResult


class Work:
    """A step that counts how often it really runs."""

    def __init__(self) -> None:
        """Start with no runs."""
        self.runs = 0

    def __call__(self, output: Path) -> None:
        """Write a fixed result and count the run.

        Args:
            output: File to write.
        """
        self.runs += 1
        output.write_text("result")


def run(root: Path, work: Callable[[Path], None], version: str = "1", pdf: str = "a") -> StepResult:
    """Run a step through a new cache object, as a new process would.

    Args:
        root: Folder of the cache.
        work: Writes the output.
        version: Version of the step.
        pdf: Value of the step's only input.

    Returns:
        The result of the step.
    """
    return StepCache(root).run("step", version, {"pdf": pdf}, "out.txt", work)


def test_the_same_work_is_done_once(tmp_path: Path) -> None:
    """A second run reuses the file and keeps the original time."""
    work = Work()
    first = run(tmp_path, work)
    second = run(tmp_path, work)

    assert work.runs == 1
    assert (first.reused, second.reused) == (False, True)
    assert second.path.read_text() == "result"
    assert second.seconds == first.seconds  # the original time, not the time to look it up


@pytest.mark.parametrize("change", [{"version": "2"}, {"pdf": "b"}])
def test_a_new_version_or_input_is_not_reused(tmp_path: Path, change: dict[str, str]) -> None:
    """Changing the version or an input runs the step again and keeps the old result."""
    work = Work()
    run(tmp_path, work)

    assert not run(tmp_path, work, **change).reused
    assert run(tmp_path, work).reused  # the earlier result is still there


@pytest.mark.parametrize("damaged", ["out.txt", "record.json"])
@pytest.mark.parametrize("damage", [Path.unlink, lambda path: path.write_text("changed")])
def test_a_damaged_result_is_made_again(
    tmp_path: Path, damaged: str, damage: Callable[[Path], object]
) -> None:
    """A missing or changed file is noticed and replaced."""
    work = Work()
    damage(run(tmp_path, work).path.with_name(damaged))

    again = run(tmp_path, work)
    assert not again.reused
    assert again.path.read_text() == "result"


def test_a_failed_step_saves_nothing(tmp_path: Path) -> None:
    """Half-finished output is removed, so the next run starts again."""

    def fail(output: Path) -> None:
        output.write_text("half a res")
        raise RuntimeError("stopped")

    with pytest.raises(RuntimeError, match="stopped"):
        run(tmp_path, fail)

    assert list((tmp_path / "step").iterdir()) == []
    assert not run(tmp_path, Work()).reused
