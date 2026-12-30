# Spreadwise

Spreadwise reads a company's annual report and extracts its key financial figures, with a page reference for each one.

Bank credit analysts often retype these figures into spreadsheets by hand, a task known as *financial spreading*. Spreadwise aims to do the first pass and send doubtful values to a person for review.

> **Status:** early development. So far, you can list and download benchmark reports.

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

- [ ] Extract three figures from two reports, end to end
- [ ] Benchmark ten figures across many companies
- [ ] Compare retrieval, fine-tuning and larger models
- [ ] Build the upload and review application
- [ ] Test other languages and publish the results

## Getting started

You need [uv](https://docs.astral.sh/uv/). It installs the right Python version and all dependencies.

```bash
uv sync
uv run spreadwise list --country NL
uv run spreadwise download FILING_ID
```

Reports are saved in `data/`, which is not committed. The filings site can be slow or refuse connections; if a download fails, wait a few minutes and try again.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).
