# Enron full run, all 254,204 unique emails (11 December 2026)

- `report.md`, `report.json`: the run report (sizes, cost, patterns).
- `findings.jsonl.xz`: every pattern result (883 rows) with its quote and email.
- `kg-dea-export/`: the graph in the shape kg-dea's Neo4j loader reads (see `docs/enron-in-kg-dea.md`).

Measured: $16.0557 spent for 241,032 emails read on Claude Haiku 5.5 through batches
($0.000067 per email, about 173 output tokens per email). 13,172 emails had no text left
after quoted replies were cut and were not sent to the model.

Not in git: the SQLite store (3.4 GB) and the raw maildir (2.6 GB, re-fetch with `uv run kg fetch --pack enron`).
The report prints the pack's $5 cap; this run used `--spend-cap 35`.
The two Cypher patterns were skipped because no Neo4j was configured for the run.

Do not re-run `kg pilot --full` expecting saved answers to be reused: answers are saved per
group of 20 emails, and the grouping changed with the fix that ends the run cleanly.

`kg-dea-export/`: 81,155 nodes (46,042 people, 21,271 organizations, 7,387 deals, 6,455 locations),
240,056 relationships (195,069 who-emailed-whom totals and 44,987 facts read from email text, each
with its quote and Message-ID), 4,050 flags, and 254,204 email records with their maildir path.
