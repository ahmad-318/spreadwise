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
    """How a saved result was made.

    Attributes:
        step: Name of the step.
        version: Version of the step's code.
        inputs: What the result was made from, as checksums or short values.
        output_file: Name of the output file, next to the record.
        output_sha256: Checksum of the output file, used to detect damage.
        seconds: Time the step took. Benchmarks report this, even for reused results.
    """

    step: str
    version: str
    inputs: dict[str, str]
    output_file: str
    output_sha256: str
    seconds: float


class StepResult(BaseModel):
    """The output file of a step, and whether it was reused.

    Attributes:
        path: Location of the output file.
        sha256: Checksum of the output file. Use it as an input to the next step.
        seconds: Time the step took when it really ran.
        reused: True if the result was already saved.
    """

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
        """Create a cache.

        Args:
            root: Folder for the results. It is created when the first result is saved.
        """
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

        Args:
            step: Name of the step, used as a folder name.
            version: Version of the step's code. Raise it whenever the code changes the output.
            inputs: Everything else that affects the output. Give files as checksums, not names.
            output_file: Name for the output file.
            make: Writes the output to the path it is given. An error it raises is passed on, and
                nothing is saved.

        Returns:
            The result, with the original time if it was reused.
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
    """Return the SHA-256 checksum of a file.

    Args:
        path: File to read.

    Returns:
        The checksum as hexadecimal text.
    """
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _key(step: str, version: str, inputs: Mapping[str, str]) -> str:
    """Return the key that identifies a result.

    Args:
        step: Name of the step.
        version: Version of the step's code.
        inputs: Everything else that affects the output.

    Returns:
        A hash that does not depend on the order of the inputs.
    """
    content = json.dumps([step, version, dict(inputs)], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def _read(folder: Path) -> StepRecord | None:
    """Read the record of a saved result and check its output file.

    Args:
        folder: Folder of the result.

    Returns:
        The record, or None if the result is missing or damaged.
    """
    try:
        record = StepRecord.model_validate_json((folder / _RECORD_FILE).read_bytes())
        intact = file_sha256(folder / record.output_file) == record.output_sha256
    except (FileNotFoundError, ValidationError):
        return None
    return record if intact else None


def _result(folder: Path, record: StepRecord, *, reused: bool) -> StepResult:
    """Build the result that a step returns.

    Args:
        folder: Folder of the result.
        record: How the result was made.
        reused: Whether the result was already saved.

    Returns:
        The result, with the full path of its output file.
    """
    return StepResult(
        path=folder / record.output_file,
        sha256=record.output_sha256,
        seconds=record.seconds,
        reused=reused,
    )
