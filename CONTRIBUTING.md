# Contributing

## Setup

```bash
make setup
```

This installs the dependencies, the browser that prints reports to PDF, and checks that run on every commit: formatting, linting, types, and the commit message format. CI runs the code checks again, plus the tests.

Before you push, run `make check` and `make test`. Run `make` to list all commands.

## Workflow

1. Create a branch from `main`.
2. Keep the change small and focused on one thing.
3. Open a pull request. Do not push directly to `main`.
4. Merge after review, using **Rebase and merge**. Every commit then lands on `main` as it is, so each one must pass the checks on its own and follow the format below.

Name branches `<type>/<short-description>`, for example `feat/filing-downloader`.

## Commit messages

We use [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>(<scope>): <summary>

<why the change was needed, if it is not obvious>
```

Example:

```text
fix(core): handle negative values in brackets

Reports print losses as (1,250). These were read as positive numbers.
```

### Rules

- Write the summary as an instruction: "add", not "added" or "adds".
- Start it in lower case, with no full stop, and aim for 72 characters or fewer.
- Use the body to explain **why**. The code already shows what changed.
- Make one logical change per commit.
- Mark a breaking change with `!`, for example `feat(api)!: rename the status field`, and explain it in the body.

### Types

| Type | Use it for |
|---|---|
| `feat` | New behaviour |
| `fix` | A bug fix |
| `refactor` | Restructuring without changing behaviour |
| `perf` | Better speed or lower cost |
| `test` | Tests only |
| `docs` | Documentation only |
| `exp` | Experiment configs, prompts and results |
| `build` | Dependencies and packaging |
| `ci` | Automated checks |
| `chore` | Other maintenance |

`exp` is our own addition, so changes that affect benchmark results are easy to find.

### Scopes

The scope is optional. Use the area of the code: `data`, `core`, `models`, `eval`, `training`, `api` or `web`.

## Docstrings

Give every module, class and function a docstring in [Google style](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings), including private ones:

```python
def file_sha256(path: Path) -> str:
    """Return the SHA-256 checksum of a file.

    Args:
        path: File to read.

    Returns:
        The checksum as hexadecimal text.
    """
```

Add `Raises` for errors the caller should expect, and `Attributes` for the fields of a class. Do not repeat types, since the annotations already give them. For a test, one line that adds something to its name is enough. Small functions inside a test do not need one.

Ruff checks the format and that public code has a docstring. It does not check private functions, or notice when a whole section is missing, so look for those in review.

## Pull requests

Describe:

- what changed and why
- how you tested it
- the effect on benchmark results, if prompts, models or extraction logic changed

## Never commit

- Secrets or API keys. Use a local `.env` file.
- Reports, uploaded documents or personal data.
- Model weights.

If a secret is committed, revoke it straight away. Deleting it in a later commit does not remove it from the history.

## Protecting the benchmark

- Do not tune prompts, models or settings on the test set.
- Do not pass answer-key values to the extractor.
- Keep each company in only one of the training, validation and test sets.
