"""Experiments and datasets, as described in the config files."""

import tomllib
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from spreadwise.core.figures import Figure
from spreadwise.data.filings import FilingId
from spreadwise.errors import SpreadWiseError


class ExperimentError(SpreadWiseError):
    """An experiment or its dataset is not valid."""


class Experiment(BaseModel):
    """One setup to measure.

    Attributes:
        dataset: File with the reports to use, relative to the current folder.
        model: Name of the model in the models file.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset: Path
    model: str


class DatasetReport(BaseModel):
    """One report in a dataset.

    Attributes:
        filing_id: ID of the filing.
        pages: Page of the group's main statement that shows each figure, starting at 1.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    filing_id: FilingId
    pages: dict[Figure, int] = Field(min_length=1)


class Dataset(BaseModel):
    """The reports that an experiment runs on.

    Attributes:
        reports: The reports, each listed once.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    reports: list[DatasetReport] = Field(min_length=1)

    @model_validator(mode="after")
    def _require_unique_reports(self) -> Self:
        """Refuse a report that is listed twice, because it would count twice.

        Returns:
            The same dataset.

        Raises:
            ValueError: If a report is listed twice.
        """
        if len({report.filing_id for report in self.reports}) < len(self.reports):
            raise ValueError("a report is listed twice")
        return self


def load_config[Config: BaseModel](path: Path, kind: type[Config]) -> Config:
    """Read a config file.

    Args:
        path: TOML file to read.
        kind: What the file describes: ``Experiment`` or ``Dataset``.

    Returns:
        The content of the file.

    Raises:
        ExperimentError: If the file is missing or not valid.
    """
    try:
        return kind.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise ExperimentError(f"Could not read {path}: {error}") from error
