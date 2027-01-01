"""Tests for saving runs, using a real MLflow database in a temporary folder."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from spreadwise.core.figures import Figure
from spreadwise.data.answer_key import Answer, Label
from spreadwise.evaluation.experiment import Dataset, DatasetReport, Experiment
from spreadwise.evaluation.scorer import ReportScore, score_figure, summarise
from spreadwise.evaluation.tracking import RunSetup, TrackingError, code_version, log_run
from spreadwise.models.gateway import ModelProfile

SETUP = RunSetup(
    name="chosen-pages",
    code_version="abc123",
    experiment=Experiment(dataset=Path("configs/datasets/dev.toml"), model="local"),
    dataset=Dataset(reports=[DatasetReport(filing_id="ABC", pages={Figure.REVENUE: 2})]),
    profile=ModelProfile(base_url="http://model.test/v1", model="small", context_tokens=9000),
)
REPORT = ReportScore(
    filing_id="ABC",
    company="Example N.V.",
    figures={Figure.REVENUE: score_figure(Answer(label=Label.AMBIGUOUS), None, None)},
    input_tokens=900,
    output_tokens=50,
    seconds=2,
)


def test_runs_on_the_same_dataset_are_saved_together(tmp_path: Path) -> None:
    """A saved run holds its scores and everything that produced them."""
    other_pages = Dataset(reports=[DatasetReport(filing_id="ABC", pages={Figure.REVENUE: 3})])
    for setup in (SETUP, SETUP, SETUP.model_copy(update={"dataset": other_pages})):
        log_run(setup, [REPORT], summarise([REPORT]), tmp_path)

    from mlflow import MlflowClient

    client = MlflowClient(tracking_uri=f"sqlite:///{tmp_path / 'mlflow.db'}")
    group = client.get_experiment_by_name("dev")
    assert group is not None
    runs = client.search_runs([group.experiment_id], order_by=["attributes.start_time ASC"])
    run = runs[0]
    first, second, changed = (found.data.params["dataset_version"] for found in runs)
    assert first == second != changed
    assert (run.info.run_name, run.info.status) == ("chosen-pages", "FINISHED")
    assert run.data.tags["code_version"] == "abc123"
    assert run.data.params["model"] == "small"
    assert run.data.metrics["input_tokens_per_report"] == 900
    assert run.data.metrics["count_not_scored"] == 1
    assert "recall" not in run.data.metrics  # there was nothing to score

    folder = next(tmp_path.rglob(run.info.run_id))
    files = {path.name: json.loads(path.read_text()) for path in folder.rglob("*.json")}
    assert files["setup.json"]["dataset"]["reports"][0]["pages"] == {"Revenue": 2}
    assert files["scores.json"]["reports"][0]["company"] == "Example N.V."


def test_a_run_that_cannot_be_saved_is_an_expected_error(tmp_path: Path) -> None:
    """The user gets a message instead of a traceback."""
    (tmp_path / "file").write_text("")
    with pytest.raises(TrackingError, match="Could not save the run"):
        log_run(SETUP, [REPORT], summarise([REPORT]), tmp_path / "file")


def test_the_code_version_shows_uncommitted_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A commit alone would point to the wrong code."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):  # set while a Git hook runs
        monkeypatch.delenv(name, raising=False)
    assert code_version() == "unknown"

    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    for command in (["init", "-q"], ["commit", "-q", "--allow-empty", "--no-verify", "-m", "x"]):
        subprocess.run(["git", *identity, *command], check=True)  # noqa: S603, S607
    assert re.fullmatch("[0-9a-f]{40}", code_version())
    (tmp_path / "new.txt").write_text("")
    assert code_version().endswith(" with uncommitted changes")


def test_only_the_tracking_module_knows_mlflow() -> None:
    """The score must not depend on a tool that we may replace."""
    for file in Path("src/spreadwise").rglob("*.py"):
        if file.name != "tracking.py":
            assert not re.search(r"(import|from) mlflow", file.read_text()), file.name
