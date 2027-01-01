"""Tests for reading experiments and datasets."""

from pathlib import Path

import pytest

from spreadwise.core.figures import Figure
from spreadwise.evaluation.experiment import Dataset, Experiment, ExperimentError, load_config
from spreadwise.models.gateway import load_profile

REPORT = '[[reports]]\nfiling_id = "ABC"\npages = { Revenue = 1 }\n'


@pytest.mark.parametrize("path", sorted(Path("configs/experiments").glob("*.toml")), ids=str)
def test_every_committed_experiment_can_be_read(path: Path) -> None:
    """A typing mistake in a config file should fail here, not halfway through a run."""
    experiment = load_config(path, Experiment)
    load_profile(Path("configs/models.toml"), experiment.model)
    assert load_config(experiment.dataset, Dataset).reports


def test_pages_are_given_for_each_figure(tmp_path: Path) -> None:
    """Figures are written with their IFRS name."""
    path = tmp_path / "small.toml"
    path.write_text(REPORT)
    assert load_config(path, Dataset).reports[0].pages == {Figure.REVENUE: 1}


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not toml",
        REPORT + REPORT,
        REPORT.replace("Revenue", "Sales"),
        REPORT + "expected = 109007000\n",
        REPORT.replace("ABC", "../ABC"),
    ],
)
def test_an_invalid_dataset_is_refused(tmp_path: Path, content: str) -> None:
    """A report listed twice would count twice, and an unknown setting would be ignored."""
    path = tmp_path / "bad.toml"
    path.write_text(content)
    with pytest.raises(ExperimentError, match=r"bad\.toml"):
        load_config(path, Dataset)


def test_a_missing_experiment_is_an_expected_error(tmp_path: Path) -> None:
    """The user gets a message instead of a traceback."""
    with pytest.raises(ExperimentError, match="Could not read"):
        load_config(tmp_path / "missing.toml", Experiment)
