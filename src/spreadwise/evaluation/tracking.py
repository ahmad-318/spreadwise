"""Saving each run in MLflow, so that setups can be compared later.

Nothing else depends on MLflow. It is part of the ``lab`` dependency group, which the product
does not install.
"""

import hashlib
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from spreadwise.errors import SpreadWiseError
from spreadwise.evaluation.experiment import Dataset, Experiment
from spreadwise.evaluation.scorer import ExperimentSummary, ReportScore
from spreadwise.models.gateway import ModelProfile


class TrackingError(SpreadWiseError):
    """A run could not be saved."""


class RunSetup(BaseModel):
    """Everything that decides the outcome of a run.

    Attributes:
        name: Name of the experiment file, without its extension.
        code_version: Version of the code, from ``code_version``.
        experiment: The experiment.
        dataset: Its dataset.
        profile: Its model.
    """

    name: str
    code_version: str
    experiment: Experiment
    dataset: Dataset
    profile: ModelProfile


def code_version() -> str:
    """Return the Git commit of the code in the current folder.

    Returns:
        The commit, with a note if there are changes that are not committed, or ``unknown``
        outside a Git repository.
    """
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        commit, changes = (
            subprocess.run(  # noqa: S603 - fixed commands, without input from outside
                [git, *command], capture_output=True, text=True, check=True, timeout=10
            ).stdout.strip()
            for command in (["rev-parse", "HEAD"], ["status", "--porcelain"])
        )
    except subprocess.SubprocessError:
        return "unknown"
    return f"{commit} with uncommitted changes" if changes else commit


def log_run(
    setup: RunSetup, reports: Sequence[ReportScore], summary: ExperimentSummary, runs_dir: Path
) -> None:
    """Save a finished run.

    Runs on the same dataset file are grouped together. Compare only those that also have the
    same ``dataset_version``, because the file can change.

    Args:
        setup: What was run.
        reports: Scores of each report.
        summary: Scores of the whole run.
        runs_dir: Folder for the MLflow database and files.

    Raises:
        TrackingError: If MLflow cannot save the run.
    """
    # MLflow sends usage data to its makers by default. It reads this when it is imported, which
    # also takes seconds, so the import is here and not at the top.
    os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"
    from mlflow import MlflowClient, MlflowException
    from mlflow.entities import Metric, Param, RunTag

    runs_dir = runs_dir.resolve()
    group_name = setup.experiment.dataset.stem
    try:
        runs_dir.mkdir(parents=True, exist_ok=True)
        client = MlflowClient(tracking_uri=f"sqlite:///{runs_dir / 'mlflow.db'}")
        group = client.get_experiment_by_name(group_name)
        group_id = (
            group.experiment_id
            if group
            else client.create_experiment(group_name, (runs_dir / "files").as_uri())
        )
        run = client.create_run(group_id, run_name=setup.name)
        run_id, now = run.info.run_id, run.info.start_time
        params = {
            "dataset_version": _dataset_version(setup.dataset),
            "model_profile": setup.experiment.model,
            **setup.profile.model_dump(),
        }
        client.log_batch(
            run_id,
            metrics=[Metric(name, value, now, 0) for name, value in _metrics(summary).items()],
            params=[Param(name, str(value)) for name, value in params.items()],
            tags=[RunTag("code_version", setup.code_version)],
        )
        client.log_dict(run_id, setup.model_dump(mode="json"), "setup.json")
        client.log_dict(
            run_id,
            {"reports": [report.model_dump(mode="json") for report in reports]},
            "scores.json",
        )
        client.set_terminated(run_id)
    except (MlflowException, OSError) as error:
        raise TrackingError(f"Could not save the run in {runs_dir}: {error}") from error


def _dataset_version(dataset: Dataset) -> str:
    """Return a short hash that changes when the reports or pages of a dataset change.

    Args:
        dataset: Dataset to identify.

    Returns:
        Twelve hexadecimal characters.
    """
    return hashlib.sha256(dataset.model_dump_json().encode()).hexdigest()[:12]


def _metrics(summary: ExperimentSummary) -> dict[str, float]:
    """Return the numbers of a summary by name.

    Args:
        summary: Scores of the whole run.

    Returns:
        The numbers. Shares that do not exist are left out, because MLflow cannot store them.
    """
    values = summary.model_dump(exclude={"outcomes"})
    metrics = {name: float(value) for name, value in values.items() if value is not None}
    for outcome, count in summary.outcomes.items():
        metrics[f"count_{outcome.name.lower()}"] = float(count)
    return metrics
