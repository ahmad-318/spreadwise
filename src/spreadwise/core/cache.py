"""Saved results of slow steps, so the same work is never done twice."""

import hashlib
import json
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import BaseModel, ValidationError

_RECORD_FILE = "record.json"


class StepRecord(BaseModel):
    """How a saved result was made. Benchmarks report these seconds, even for reused results."""

    step: str
    version: str
    inputs: dict[str, str]
    output_file: str
    output_sha256: str
    seconds: float


class StepResult(BaseModel):
    """The output file of a step, and whether it was reused."""

    path: Path
    sha256: str
    seconds: float
    reused: bool


class StepCache:
    """Keeps each result under ``root/<step>/<key>/``.

    The key covers everything that can change the result: the step's version and its inputs.
    When one of them changes, the key changes, so an outdated result is never found.
    """

    def __init__(self, root: Path) -> None:
        self._root = root

    def run(
        self,
        step: str,
        version: str,
        inputs: Mapping[str, str],
        output_file: str,
        make: Callable[[Path], None],
    ) -> StepResult:
        """Return the saved result, or call ``make`` to write it and then save it.

        Give files as checksums in ``inputs``, not as names. Raise ``version`` whenever the
        step's code changes what it produces.
        """
        folder = self._root / step / _key(step, version, inputs)
        saved = _read(folder)
        if saved is not None:
            return _result(folder, saved, reused=True)

        folder.parent.mkdir(parents=True, exist_ok=True)
        # Work in a temporary folder, so an interrupted run never looks finished.
        with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".part-") as temporary:
            work = Path(temporary) / "result"
            work.mkdir()
            started = time.perf_counter()
            make(work / output_file)
            record = StepRecord(
                step=step,
                version=version,
                inputs=dict(inputs),
                output_file=output_file,
                output_sha256=file_sha256(work / output_file),
                seconds=time.perf_counter() - started,
            )
            (work / _RECORD_FILE).write_text(record.model_dump_json(indent=2), encoding="utf-8")
            if folder.exists():  # a damaged result, since _read did not accept it
                shutil.rmtree(folder)
            work.rename(folder)
        return _result(folder, record, reused=False)


def file_sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _key(step: str, version: str, inputs: Mapping[str, str]) -> str:
    content = json.dumps([step, version, dict(inputs)], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def _read(folder: Path) -> StepRecord | None:
    """Return the record of a saved result, or None if it is missing or damaged."""
    try:
        record = StepRecord.model_validate_json((folder / _RECORD_FILE).read_bytes())
        intact = file_sha256(folder / record.output_file) == record.output_sha256
    except (FileNotFoundError, ValidationError):
        return None
    return record if intact else None


def _result(folder: Path, record: StepRecord, *, reused: bool) -> StepResult:
    return StepResult(
        path=folder / record.output_file,
        sha256=record.output_sha256,
        seconds=record.seconds,
        reused=reused,
    )
