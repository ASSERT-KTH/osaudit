# osaudit

Automated open-science audit framework.
osaudit report severy claim of a scientific paper that is not traced, mechanically, to the evidence that supports it. A number to a results file, a quote to a page of a verified source, a result to the instrument and the input that produced it. 

What a repository must contain to be auditable is specified in the [conventions](https://github.com/ASSERT-KTH/assert-research-agent/blob/main/CONVENTIONS.md), shared with the [research agent](https://github.com/ASSERT-KTH/assert-research-agent), which enforces them while the work is done; `osaudit` checks them afterwards, from the repository alone.

## Install

    uv venv && uv pip install -e '.[dev]'

PDF input needs poppler's `pdftotext` (poppler-utils). osaudit takes `$OSAUDIT_PDFTOTEXT`, else the first `pdftotext` on PATH that is poppler's: another engine under that name splits pages and numbers differently, so it is skipped.

## Usage

In the paper repository, write `osaudit.toml` (the former name `audit.toml` is still read when no `osaudit.toml` exists):

```toml
schema = "https://github.com/ASSERT-KTH/assert-research-agent/blob/main/schemas/audit-v1.json"   # mandatory, the first line

[paper]
tex = ["paper/sections/*.tex"]      # or: pdf = "paper/main.pdf"
md = ["findings-*.md"]              # explicitly declared Markdown papers (front matter optional)

[results]                           # optional: a paper without a study audits its quotes only
files = ["study/results/*.json"]
instruments = ["study/*.py"]        # the code that produces the results

[[results.depends]]                 # optional: hidden imports and other command-invisible dependencies
file = "study/results/survey.json"
instruments = ["study/survey.py", "study/_common.py"]

[[results.manual]]                  # a results file made by a person
file = "study/results/labels_check.json"
by = "A. Author"
date = "2026-10-17"
reason = "the author checked 20 labels of the classifier"

[[numbers.derive]]                  # a number computed from results values
value = "392"
expr = "panel.overall.total - panel.overall.answers.yes"

[[numbers.allow]]                   # a number the study does not produce
value = "2,000,000"
reason = "population size published by the cited census"
cite = "census2020"
file = "paper/results.tex"
line = 18                           # optional exact scope: file + line + occurrence
occurrence = 1                      # first equal value on that line

[[quotes]]                          # a quote as read in its source
key = "doe2001archive"              # BibTeX key
text = "We call the archive the second memory of a laboratory, after the minds of its members."
version = "publisher"               # publisher|author-pdf|preprint|reprint|abstract|secondary
url = "https://doi.org/10.1000/doe2001"
page = "12"                         # omitted for an abstract
date = "2026-10-01"                 # read on
status = "verified"                 # verified|unverified

[study]                             # optional: where the study keeps its files (defaults shown)
prereg = "prereg"
explore = "explore"
experiments = "experiments"
results = "results"
```

Then:

    osaudit                     # every check (static parts)
    osaudit numbers             # every printed number traced to results, derivation or allow
    osaudit quotes              # every cited quote verbatim in a verified [[quotes]] entry
    osaudit results             # every results file has a provenance that still holds
                                # staleness defaults to configured instruments named by its
                                # recorded command; explicit results.depends takes precedence,
                                # and no command match conservatively means every instrument
    osaudit results --inputs    # ... and its inputs still have their recorded sha256
    osaudit results --rerun     # ... and its command, rerun at its time anchor, prints the same
    osaudit study               # every confirmatory result pre-registered, unamended, on unseen data
    osaudit schema              # every structured data file names its schema URL
    osaudit CHECK --json        # a JSON array of findings, [] when clean
    osaudit CHECK --root PATH --config FILE
    osaudit coverage --json       # opt-in document/result/claim inventory and masked regions

One line per finding, `file:line: rule: message` (for a PDF, the line is the page):

    paper/results.tex:6: numbers/untraced: 392 matches no results value, derivation or allow entry; candidate expr: panel.overall.total - panel.overall.answers.yes | survey.complete - panel.overall.answers.yes
    osaudit.toml:8: numbers/derive-mismatch: 70.0% declared, but ages.by_age["<30"].holds / ages.by_age["<30"].informative = 0.625, printed 62.5%
    paper.tex:2: quotes/mismatch: ``the only memory of a laboratory'' is not verbatim in the entry of doe2001archive (closest: osaudit.toml:4)
    study/results/survey.json:1: results/no-provenance: no 'provenance' block
    study/ages.py:12: results/wall-clock: datetime.now( reads the clock or a file time; read the time anchor from $OSAUDIT_NOW instead
    results/passrate.json:9: study/data-reused: input data/test/part.csv has the sha256 of an input of results/look.json, which is not confirmatory and ran no later than this run

Exit status: 0 clean, 1 findings, 2 the audit could not run (configuration, input).

### Producing results

Produce each results file through `osaudit run`, which records its provenance (command, inputs and their sha256, git commit, time anchor) in the file:

    osaudit run --input data/answers.csv -o study/results/survey.json -- python study/survey.py data/answers.csv

Every `--input` is inside the repository, so that anyone with a clone can resolve it. An input that lives elsewhere (a scratch directory, a dataset too large to commit) is declared with `--external PATH SOURCE`, where SOURCE says where to get it (a URL, or a description); the provenance records its absolute path, its sha256 and its `source`:

    osaudit run --external /data/swebench.parquet https://huggingface.co/datasets/x/swebench -o results/r.json -- python study/r.py /data/swebench.parquet

A run that reads no data (the stimuli live in the instrument's code, a generation run) says why with `--no-input REASON`; the provenance then records `"inputs": []` and that `no_input` reason:

    osaudit run --no-input "the 40 prompts are in study/gen.py" -o results/gen.json -- python study/gen.py

The instrument prints its results as a JSON object on stdout, and reads the time anchor from `$OSAUDIT_NOW` instead of the clock. Its instruments must be committed; `run` refuses otherwise. A clock read that is justified carries `# osaudit: allow results/wall-clock -- <reason>` on its line.

What ran where the local command cannot see (a remote GPU host) is reported by the instrument itself, as a top-level `environment` object next to its results; `run` moves it into the provenance, since it is not a result:

```json
{"accuracy": 0.81, "environment": {"python": "3.12.3", "packages": {"vllm": "0.6.3", "inspect-ai": "0.3.40"},
                                   "models": {"meta-llama/Llama-3.1-8B": "<snapshot revision>"}, "host": "gpu1"}}
```

`osaudit results` reports `results/env-drift` when a run records another `python`, another version of a package, or another revision of a model repository than the first run (by `now`) of the same study and instruments; a model or package one of them lacks is not a drift, and other keys are recorded only.

When an instrument changes in a way that cannot affect a result (a new option for another run), its results file becomes `results/stale`. Instead of replacing it, verify it:

    osaudit run --verify -o study/results/survey.json

This reruns the recorded command at HEAD, on the recorded inputs (which must still have their sha256) at the recorded time anchor. If the results are the same, it appends `{"commit": HEAD}` to the provenance's `verified` list, and `results/stale` then measures from that commit; the original commit and anchor stay recorded. If they differ, nothing changes (exit 2).

An existing Python verifier can keep its assertions and human-readable output. Add a global `result = {...}` dictionary or a zero-argument `def result(): return {...}` containing the values it actually verifies, then run it through the standard adapter:

    osaudit run --input data/answers.csv -o results.json -- python -m osaudit._legacy_adapter verify.py

The adapter executes the verifier, redirects its diagnostic stdout to stderr, and emits exactly one JSON object from the declared `result`. Extra verifier arguments follow its path. Assertions still execute: a failure, missing result, non-object result, or value that JSON cannot represent produces no result object and a nonzero adapter status. Human-readable stdout is never parsed into results.

### Confirmatory and exploratory results

A run says which kind of result it produces, and the provenance records it (`mode`, `study`):

    osaudit run --prereg prereg/2026-10-21-passrate.md --input data/test -o results/passrate.json -- python experiments/passrate.py data/test
    osaudit run --explore explore/2026-10-20-look.md --input data/train.csv -o results/look.json -- python explore/look.py data/train.csv

Before committing a pre-registration, check it against the exact command and inputs of the run it licenses; nothing runs, and the data need not exist yet:

    osaudit run --prereg prereg/2026-10-21-passrate.md --dry-run --input data/test -o results/passrate.json -- python experiments/passrate.py data/test

It prints each refusal of `run --prereg` as `FILE:1: RULE: MESSAGE` (exit 1), or nothing (exit 0); `study/amended` names an uncommitted change made without an `[[amendments]]` entry.

A pre-registration and an exploration log are Markdown files with TOML front matter, in the formats of the conventions. `run --prereg` refuses, before the command sees any data, a run that `osaudit study` would reject. `run --explore` refuses a run whose log is not valid, or that reads the log's own `holdout` (by path, or as a copy under another name) before a confirmatory run has read it. `osaudit study` then proves, for every confirmatory results file, from git alone:

- `study/not-preregistered`: its pre-registration is committed at the run's commit, with valid front matter (hypothesis, data, alpha, m, correction, ...);
- `study/prereg-mismatch`: the command runs a registered experiment, and every input is inside the registered data;
- `study/amended`: the registration did not change between its first commit and the run without an `[[amendments]]` entry, and no amendment was made after data was seen. The finding names each commit that changed it unrecorded, and says whether `data_seen = false` is certain (none of the registered data was committed yet at that commit);
- `study/amended`, scoped: an amendment made after data was seen makes the whole result exploratory, unless it has a `scope`. A registration may name its decisions and the checks that gate them, and an amendment may then name the ones it touches:

  ```toml
  decisions = ["H1", "H2"]            # the registered decisions (tests)
  [checks]
  integrity = ["H1", "H2"]            # a registered check, and the decisions it gates
  [[amendments]]
  date = "2026-10-22"
  data_seen = true
  what = "H2 threshold 0.6 -> 0.5"
  why = "..."
  scope = ["H2"]                      # decisions or checks; a check counts as every decision it gates
  ```

  The decisions in the scope of a post-data amendment, and those gated by the checks in it, are exploratory; the others stay confirmatory. `run --prereg` records each decision's mode in the provenance (`"decisions": {"H1": "confirmatory", "H2": "exploratory"}`), and `study/amended` reports an affected decision the provenance does not mark exploratory. When the scopes cover every decision, the result is exploratory, as without a scope. Numbers of the paper are still labelled per results file, not per decision;
- `study/data-reused`: no input was seen before the run, as an input of an exploratory or unlabelled result whose run (`now`) is not later (same sha256, under any name), or in the `data_seen` of an exploration log committed before the run: in the history of its commit (git ancestry, which survives a rebase), or else with a committer date no later than the run. Exploring a confirmed result's data afterwards leaves the confirmation intact, but spends the data: a later `run --prereg` on it is refused.

And for every exploratory one, `study/holdout-touched`: no input is in the `holdout` of its own log (by path), unless a confirmatory run had already read it.

A row-level holdout (a pilot on 20 of 103 problems, the confirmatory run on the 83 others) is declared on both sides. The exploration log records the rows it saw, by key, inline or as a file with one value per line:

```toml
seen_keys = [{path = "data/problems.parquet", key = "task_id", values = ["t01", "t07"]},
             {path = "data/other.jsonl", key = "id", file = "explore/seen-ids.txt"}]
```

and the run declares an input made from seen data, with the key that identifies its rows:

    osaudit run --prereg prereg/x.md --input data/held.json --derived-from data/held.json data/problems.parquet task_id -o results/x.json -- python experiments/x.py data/held.json

`study/data-reused` then reports a derived input that holds a seen key value, or whose source was seen with no `seen_keys` recorded for it (then all of it counts as seen). Keys are read from JSON (a list of objects, or an object holding one), JSON Lines, CSV and, with pyarrow installed, Parquet. A confirmatory input without `--derived-from` that a committed script (other than the run's own) names together with seen data is `study/derived-undeclared`: re-saving seen rows under a new name does not make them unseen.

A results file without a mode is unlabelled: exploratory, since nothing shows it is confirmatory. In a repository where no result has a mode, these rules are silent. Otherwise a printed number traced only to exploratory results (or a derivation with an exploratory operand) must say "exploratory" in its paragraph (in a PDF, its page): `numbers/exploratory-unlabelled`.

### Results values

The `provenance` block is not a result and is never matched. A value is named `<file stem>.<key>...`, with `["key"]` for keys that are not identifiers and `[i]` for list indices: `ages.by_age["<30"].share`. A printed number matches a value within half a unit of its last digit; a percent matches 100·v. A minus sign (`-` or `−`) right before a number is its sign, so `-0.19` matches −0.19 and not 0.19; a dash glued to a word, a number or another dash is not a sign (`10-20`, `3--7`, `GPT-4`). `NaN` and `Infinity` are not values: nothing matches them, and an expression naming one is `numbers/derive-unknown`.

A match traces a number only if few numbers printed like it match too. Results that hold raw outputs (per-layer curves, per-example scores) hold so many values that any 2- or 3-decimal number in [0, 1] is within half a unit of one. When more than 50 of the 100 nearest numbers with the same decimals (and percent sign) also match a value, the direct match is `numbers/chance-match`: declare the number in `[[numbers.derive]]` with the name of its value (`expr = "raw.scores[420]"`; the closest values are proposed). Better, write results that hold the cited quantities, not the raw outputs. Expressions allow `+ - * /`, parentheses and numeric constants, and are never evaluated as Python.

Candidates proposed for an untraced number are single operations over counts (sums, differences, shares), ranked by closeness in the results tree; none is proposed when more than 1,000 print as the number. They are hints: nothing is accepted until written into `osaudit.toml`.

### What is not audited as a number

LaTeX comments, `tikzpicture` and verbatim environments, verbatim quotes (` ``...'' `, audited as quotes), arguments of `\input \label \cref \cite \url \begin` and similar, parts of a document (`Section 4.3`, `Table~1`, `p.~107`), and numbers glued to a word (`123d0d04`, `3.0cm`, `RQ1`). In a PDF: numbered citations, list labels, lines holding only a number, and everything after the last "References" heading.

### Markdown documents

A Markdown document (`[paper] md`, alone or with LaTeX or a PDF) is audited because it is explicitly declared; TOML front matter (`+++ ... +++`) is optional. This makes third-party manuscripts auditable without editing them. Undeclared Markdown files are never read. Front matter that does not parse stops the audit. Its numbers are audited as a paper's; not audited are the front matter itself (data, not prose), fenced and inline code, link and image targets, HTML comments, double-quoted text, TeX inline/display math, numbered citations and cross-references, the bibliography after the final "References" heading, dates (`2026-10-20`), parts of a document, list labels and table separator rows. Masking math removes formula components, not quantitative prose such as "40 states". In a range with one percent sign (`89–100%`), both ends are percents. The context of `numbers/exploratory-unlabelled` is the paragraph. Quotes are audited in LaTeX and PDF only.

### Quotes

A quote is ` ``...'' ` with a citation in the same sentence (the nearest after it, else before it); its page is the `p.~X` of that citation. It must be verbatim, after normalization of LaTeX, typography and case, in the full sentence of an entry for that key; `[...]` marks a cut. In a PDF, citations are numbered, so a quote `“...”` matches any entry by its text.

### Schema URLs

Every structured data file names its schema in a mandatory `schema` key, the URL of a JSON Schema in [assert-research-agent/schemas](https://github.com/ASSERT-KTH/assert-research-agent/tree/main/schemas): `osaudit.toml` itself (`audit-v1`; without it the audit cannot run, exit 2), the results `provenance` block (`osaudit run` writes it), the front matter of audited Markdown documents, pre-registrations (`[study] prereg/*.md`) and exploration logs (`[study] explore/*.md`). `osaudit schema` reports `schema/missing` and `schema/unknown` (a URL that is not the schema for that kind of file); `run --prereg` refuses a pre-registration without it.

## License

MIT
