# Enron pilot, 10,000-email sample (11 December 2026)

- `report.md`, `report.json`: the pilot report (sizes, cost, patterns).
- `enron.sqlite.xz`: the full SQLite store, compressed (175 MB unpacked). It holds the sampled
  emails, the header graph, the model's extracted facts with quotes, rejected facts, flags,
  pattern findings, the spend log and the cached model answers.

To browse it:

```bash
mkdir -p state && xz -dc results/enron-pilot-10k/enron.sqlite.xz > state/enron.sqlite
uv run kg serve --pack enron
```

Measured: $0.6239 spent for 9,434 emails read on Claude Haiku 5.5 through batches
($0.000066 per email, about 162 output tokens per email).
