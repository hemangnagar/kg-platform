# Putting the Enron results inside the kg-dea app

The plan for one frontend with a dropdown that switches between real data (Enron) and the
synthetic data (cables and call records) that kg-dea serves today. Nothing here has been
done to kg-dea or to Azure. It is written from reading kg-dea's code at its `main` branch
on 11 December 2026.

## What kg-dea does today

- **System of record is SQLite, not Neo4j.** `inteldoc/store.py` holds `evidence` (one row
  per fact: cable, paragraph, subject, predicate, object, date, until_date, classification,
  controls, agency) and `cables` (the full text). Entities come from the world file
  (`inteldoc/world.py`, `expanded.json`).
- **Neo4j serves traversals only** (`inteldoc/neo.py`): the explorer, neighbourhoods and
  question retrieval. It returns row ids and the app maps them back to SQLite rows. Without
  Neo4j the app uses an in-memory edge list.
- **The loader replaces the whole graph.** `neo.load()` starts with
  `MATCH (n) ... DETACH DELETE n`, always uses the database named `neo4j`, and writes a
  fixed list of properties. It has no slot for a quote or a dataset name.
- **The deploy kit installs Neo4j Community** (`deploy/neo4j.sh`), which has one database.
- **One dataset per process.** The corpus path and the world are module globals
  (`store.DB`, `world()`), and no API call names a dataset.

## What the export gives you

`packs/enron/export_kg_dea.py` writes four files (see the export's own README for counts):

| File | Matches in kg-dea | Extra keys |
|---|---|---|
| `entities.jsonl.xz` | the entity list passed to `neo.load()` | `dataset` |
| `evidence.jsonl.xz` | the `evidence` rows passed to `neo.load()`; `cable` is the email's Message-ID | `dataset`, `quote`, `start`, `end`, `lane`, `count` |
| `emails.jsonl.xz` | nothing yet; one line per email with sender, recipients, date, subject and its path in the maildir | |
| `flags.jsonl.xz` | nothing yet; flagged passages with their quote and email id | |

Every id starts with `enron:` so it cannot collide with a synthetic id.

Two ways to load it:

1. **kg-dea's own loader, unchanged.** It reads the two files as they are. It keeps the
   email id and drops the quote and the dataset tag, and it deletes the synthetic graph
   first. Use it only on a Neo4j that holds nothing else.
2. **`packs/enron/load_neo4j_alongside.py`.** Same node and relationship shapes. It deletes
   only nodes tagged `enron`, keeps the quote, and tags every node and relationship. With
   `--tag-untagged synthetic` it also tags the data that was already there. With
   `--database enron` it loads into a separate database.

## Keeping the two datasets apart in Neo4j

- **If the Azure Neo4j is Community** (what `deploy/neo4j.sh` installs): one database, a
  `dataset` property on every node and relationship. Run the side-by-side loader once with
  `--tag-untagged synthetic`. kg-dea's queries then need `n.dataset = $dataset`; the one
  place to add it is `_filter()` in `inteldoc/neo.py`.
- **If it is Enterprise or Aura**: create a database named `enron` and load with
  `--database enron`. kg-dea then picks the database by dataset instead of hard-coding
  `neo4j` (four places in `inteldoc/neo.py`).
- To find out which it is: `/api/runtime` on the running app reports the edition.

Either way, three things in `inteldoc/neo.py` have to change before both datasets can live
together: `load()` must delete only its own dataset, the `Meta` node and `ready()` check
must be per dataset, and the relationship properties must include `quote`.

## The dropdown

- **Frontend** (`inteldoc/static/index.html`): a `#dataset` select beside the existing
  `#persona` select. The `api()` helper adds `dataset=` to every call, the same way
  `persona=` travels now. Changing it clears the `names` cache, closes any open card and
  calls `refresh()`.
- **Backend** (`inteldoc/app.py`): each route takes `dataset`. Replace the globals with a
  small per-dataset context: corpus directory, entity list, Neo4j database or tag. The
  response cache is already keyed by corpus path (`current_version()`), so cached answers
  will not leak across datasets.
- **Enron as a second corpus directory.** The cards and lists read SQLite, so Enron needs
  its own `manifest.sqlite` with the `evidence` rows (add a `quote` column) and an entity
  list in place of the world file. Both convert directly from the export files.
- **Hide what Enron does not have**: handling marks and the access-level switch (every
  Enron row is `U`), call records, the world bible and the scorecard.
- **Label it.** The header says "SYNTHETIC ENVIRONMENT" today. With Enron selected it
  should say the data is real and public.

## Raw emails in Azure Blob Storage

- One private container, for example `enron-emails`. No public access.
- Upload only the emails listed in `emails.jsonl.xz`, each under the `path` given there
  (`<mailbox>/<folder>/<number>.`). That is the deduplicated set the graph was built from.
- The app reads blobs on the server with its managed identity and returns the email
  through `/api/cables/{id}?dataset=enron`. The browser never gets a storage URL or key.
- Look the path up by Message-ID from `emails.jsonl.xz` (load it into the Enron SQLite as
  an `emails` table).
- Highlight a fact's quote by searching for its text in the body. `start` and `end` count
  characters after quoted replies were cut, so they do not line up with the raw file.
- The corpus is public, and it still holds real people's personal details. Keep it behind
  the app's sign-in.

## Person and deal cards

`/api/entity/{id}` already builds the card from the entity record and the visible rows.
With the dataset context it works for Enron ids too. What changes per dataset:

- **Person card (Enron)**: name; aliases, which include the person's email addresses;
  employer (`domain_name`); then facts grouped by kind, each with its quote and a link that
  opens the email. `emailed` rows are per-pair totals (count, first and last date) with no
  single email; list the emails between the two people from the `emails` table.
- **Deal card (Enron)**: who is party to it (`party_to`), who is involved (`involved_in`),
  each with quote and email link, in date order.
- **Synthetic cards** stay as they are.
- A card always belongs to the dataset chosen when it was opened. Ids carry the dataset
  prefix, so a stale card cannot fetch the other dataset's facts.

## Order of work

1. Check the Neo4j edition on Azure (decides tag or separate database).
2. kg-dea: dataset context in `app.py` and `store.py`; `quote` column; `neo.py` changes above.
3. Build the Enron corpus directory from the export; load Neo4j with the side-by-side loader.
4. Upload emails to the container; add the email endpoint.
5. Frontend dropdown, labels, and hiding synthetic-only panels.
6. Run kg-dea's Neo4j parity tests (`tests/test_neo4j.py`) for both datasets.

## What was checked and what was not

Checked, on a throwaway Neo4j Community 5.26 in the build container with the
10,000-email pilot export:

- kg-dea's unchanged `neo.load()` reads the export (12,650 nodes, 30,303 relationships)
  and its `neighborhood_rids()` traverses it.
- The side-by-side loader leaves existing nodes and the `Meta` node alone, creates no
  relationship across datasets, gives the same counts when run twice, and keeps the quote.

Checked with the full export in `results/enron-full/kg-dea-export` (81,155 nodes, 240,056
relationships), on the same throwaway Neo4j:

- kg-dea's unchanged `neo.load()` loaded it in 38 seconds.
- The side-by-side loader loaded it in 38 seconds.

Not checked:

- Which Neo4j edition and version actually runs on Azure, and whether it is reachable.
- The `--database` path, which needs Enterprise or Aura.
- Memory for the full export under `deploy/neo4j.sh`'s 1 GB heap. The scratch Neo4j ran
  with its default settings.
- Any kg-dea code change described here. None was made.
- Anything in Azure Blob Storage. Nothing was uploaded.
