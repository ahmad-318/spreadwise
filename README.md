# Spreadwise

Spreadwise reads a company's annual report and extracts its key financial figures, with a page reference for each one.

Bank credit analysts often retype these figures into spreadsheets by hand, a task known as *financial spreading*. Spreadwise aims to do the first pass and send doubtful values to a person for review.

> **Status:** early development. So far, you can download benchmark reports, convert them to PDF and page text, see the expected values for three figures, extract those figures with a local model from pages you choose, and score the results.

## The question

**What is the cheapest setup that reaches the accuracy a bank needs, using a model it can host itself?**

The project includes a benchmark to answer this. It compares:

- a simple prompt on the full report
- the same prompt with a strict output format
- retrieval (RAG), which gives the model only the relevant pages
- retrieval with a fine-tuned small model
- retrieval with a larger model

## How it works

```mermaid
flowchart LR
    PDF[PDF report] --> Text[Page text]
    Text --> Retriever[Find relevant pages]
    Retriever --> Extractor[Extract figures]
    Model[Local, GPU or API model] <--> Extractor
    Extractor --> Normaliser[Normalise units and signs]
    Normaliser --> Checks[Automatic checks]
    Checks --> Review[Human review]
    Normaliser --> Scorer[Benchmark scorer]
    Key[Answer key from tagged filings] --> Scorer
```

The product and the benchmark share the same extraction code. The model copies what is printed on the page; ordinary code handles units, scale and signs.

## Figures

| Statement | Figures |
|---|---|
| Income statement | Revenue, operating profit, profit for the year, basic earnings per share |
| Balance sheet | Total assets, current assets, total equity, equity attributable to owners of the parent, cash and cash equivalents |
| Cash flow statement | Net cash from operating activities |

"Not reported" is a valid answer.

## Data

The benchmark uses public annual reports from [filings.xbrl.org](https://filings.xbrl.org) in ESEF, the EU's format for listed companies. Their figures carry machine-readable tags, which provide the answer key. The tags are removed before a model sees the report.

We start with Dutch-listed companies that report in English, then test reports in Dutch and French.

## What we measure

- **Quality:** precision, recall, invented values and correct page references
- **Usefulness:** the share of values that could safely skip human review
- **Cost:** cost per correct value, time per report and memory use

## Roadmap

- [x] Extract three figures from two reports, end to end
- [ ] Benchmark ten figures across many companies
- [ ] Compare retrieval, fine-tuning and larger models
- [ ] Build the upload and review application
- [ ] Test other languages and publish the results

## Getting started

You need [uv](https://docs.astral.sh/uv/) and `make`. `make setup` installs the right Python version, all dependencies, the commit checks and a separate copy of Chromium (about 200 MB), which prints reports to PDF. It does not touch your own browser.

```bash
make setup
uv run spreadwise list --country NL
uv run spreadwise download FILING_ID
uv run spreadwise text FILING_ID --page 101
uv run spreadwise answers FILING_ID
```

To extract figures, install [Ollama](https://ollama.com) and download a model (6 GB). Start Ollama in one terminal and keep it running:

```bash
make model
```

Then, in another terminal:

```bash
ollama pull ministral-3:8b   # only the first time
uv run spreadwise extract FILING_ID --pages 101 103
```

Models and hosts are listed in [configs/models.toml](configs/models.toml). If the Ollama app is already running, quit it first: `make model` sets the context length that we need.

To measure a setup, run an experiment. It extracts the figures from every report in a dataset, compares them with the tagged values and saves the scores in MLflow:

```bash
uv run spreadwise run configs/experiments/chosen-pages-ministral-8b.toml
make runs   # then open http://localhost:5001
```

An experiment is a small file that names a dataset and a model. Download the reports in the dataset first. Model replies are saved, so a run that was interrupted continues where it stopped.

Reports and converted files are saved in `data/`, which is not committed. A second run reuses them. Run `make` to see the development commands. The filings site can be slow or refuse connections; if a download fails, wait a few minutes and try again.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).
