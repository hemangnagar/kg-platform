# kg-platform

One engine for building knowledge graphs, and a small folder of YAML (a "pack") for each use case.
Adding a use case means writing a pack, not changing code. The engine never names a use case; a test
checks that.

Shipped packs:

- `childcare`: a synthetic child care subsidy dataset with eight planted problems (over capacity,
  double billing, shared bank accounts and addresses, billing after closure, payment spikes). Free to
  run, no model calls.
- `enron`: the public Enron email corpus. Headers become a graph for free; Claude Haiku reads only the
  email bodies, and only when you run the paid pilot yourself.

## Quick start

```bash
uv sync --extra dev               # or: python -m venv .venv && .venv/bin/pip install -e ".[dev]"
uv run kg run --pack childcare    # about 5 seconds, prints "checks: 8 of 8 passed"
uv run kg serve --pack childcare  # http://127.0.0.1:8000
uv run pytest                     # 15 tests, no network, no API calls
```

(With an activated virtualenv, drop the `uv run` prefix.)

Try the Enron pack on the small stand-in mailbox that ships with it (invented people, recorded
model answers, nothing paid):

```bash
uv run kg --data-dir packs/enron/fixtures run --pack enron
uv run kg --data-dir packs/enron/fixtures serve --pack enron
```

## The Enron pilot (the only step that costs money)

Free steps (no credentials needed, nothing is sent to any model):

```bash
uv run kg fetch --pack enron   # downloads https://www.cs.cmu.edu/~enron/enron_mail_20150507.tar.gz
                               # into packs/enron/data/ and unpacks maildir/ (about 1.7 GB; resumable)
uv run kg pilot --pack enron   # dry run: samples 10,000 emails, builds the free header graph,
                               # prints the cost estimate, writes state/reports/enron-latest.md
uv run kg serve --pack enron   # browse the header graph at http://127.0.0.1:8000
```

The paid step, for the owner to run:

```bash
ant auth login                 # or put ANTHROPIC_API_KEY in .env (see .env.example; .env is never committed)
uv run kg pilot --pack enron --confirm-spend
```

What `--confirm-spend` does, in order:

1. Refuses to start if the estimate (assuming no cache hits) plus anything already spent on this pack
   would pass the pack's cap (`spend_cap_usd`, $5 for Enron).
2. Sends a smoke batch of 1,000 emails through the Message Batches API (half price).
3. Stops if that batch cost more than 1.5 times the estimate per email.
4. Sends the rest, then resolves, indexes, runs the patterns and writes the report.

On the real corpus (dry run, December 2026) the 10,000-email sample has 9,434 emails with new text to
read, and the estimate is about $0.96 on Claude Haiku 5.5 through batches ($0.98 if the cache never
hits). Most of that is the assumed 350 output tokens per email, which only the smoke batch can confirm.
Every answer is cached by request, so re-running after a crash does not pay twice.

## How it works

```
sources ──► structured lane (free, deterministic) ──┐
        └─► text lane (LLM reads free text only) ───┼─► SQLite store ─► resolve ─► graph view ─► patterns ─► report
                                                    │   (provenance on        (merges, never      + search screen
                                                    │    every fact)          deletes)
```

- **Two lanes.** Anything already structured (CSV columns, email headers) is mapped by YAML. The model
  only reads free text. Every fact it returns must quote the text; quotes that are not in the text are
  rejected and kept in a `rejected` table so you can see them.
- **Provenance.** Every entity and edge records its document, field or quote, lane and run.
- **Resolution.** Derived entities (for example a person from `first.last@domain`), shared-neighbor
  rules, alias files, fuzzy names with nicknames, and manual same/different overrides. Merges are
  recorded, never destructive; `kg explain <id>` shows why things merged.
- **Patterns.** Reusable templates (`flagged_documents`, `bridge_nodes`, `burst`, `shared_identifier`,
  `over_limit`, `duplicate_claim`, `edge_outside_window`, `path_between`, `community_outliers`) filled
  in from `patterns.yaml`, or raw Cypher when Neo4j is running.
- **Golden checks.** `golden.yaml` says what a correct run must find. `kg run` prints how many pass.

## Writing a pack

```
packs/<name>/
  pack.yaml        sources, optional fetch, sample, cost cap
  schema.yaml      document, entity and relationship types; flags; derived edges
  structured.yaml  how columns or headers become entities and edges
  extract.yaml     text lane: on or off, model, which field, instructions
  examples/*.yaml  worked examples for the prompt (quotes must appear in the text)
  resolve.yaml     derive, same_if, aliases, fuzzy names, overrides
  patterns.yaml    templates with parameters, or Cypher
  views.yaml       what the search screen shows first
  golden.yaml      checks a correct run must pass
```

`kg validate --pack <name>` checks the files against each other before any data is read. Start by
copying `packs/childcare` (no text lane) or `packs/enron` (both lanes).

## Optional pieces

- **Neo4j** (`docker compose up -d neo4j`, then set the `KG_NEO4J_*` values from `.env.example`) mirrors
  the graph for Cypher patterns. Without it, Cypher patterns are reported as skipped.
- **Local models:** `kg run --provider ollama` uses a local Ollama server for the text lane at no cost.

## Not built yet

- Vector search over document text (the brief's embedding index). Search today is SQLite full-text
  (BM25) over entities and documents.
- The live Claude calls and the Neo4j mirror have not been run end to end. The real Enron download and
  the free dry-run pilot have (517,401 files, 150 mailboxes).
- `packs/enron/golden.yaml` still holds the stand-in mailbox's answers, so on the real corpus
  `kg pilot` prints `checks: 1 of 8 passed`; that is expected until real known answers replace them.
