"""Load the Enron export into a Neo4j that already holds another dataset, without touching that dataset.

kg-dea's own loader (inteldoc/neo.py, load()) reads the export files as they are, but it
deletes the whole graph first and does not store the quote or a dataset tag. This loader
writes the same node and relationship shapes and differs in three ways:

  - it deletes only nodes whose `dataset` property equals this dataset, then loads
  - every node and relationship gets `dataset`, and relationships keep `quote`, `start`, `end`
  - `--database NAME` loads into a separate database (Neo4j Enterprise or Aura only;
    the database must already exist)

    KG_NEO4J_URI=bolt://127.0.0.1:7687 KG_NEO4J_PASSWORD=... \\
      uv run --with neo4j python packs/enron/load_neo4j_alongside.py --export results/enron-full/kg-dea-export

`--tag-untagged NAME` also sets dataset=NAME on nodes and relationships that have none
(the data that was there before). It is off unless asked for, because it changes that data.
"""

from __future__ import annotations

import argparse
import json
import lzma
import os
import re
from pathlib import Path

MARK = "Unclassified"  # what kg-dea's marking.label('U', '') returns


def _lines(path: Path):
    with lzma.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def _batches(it, n):
    buf = []
    for x in it:
        buf.append(x)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


def _name(s: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", s):
        raise ValueError(f"{s!r} can't be used as a Neo4j label or relationship type")
    return s


def load(driver, export: Path, database: str = "neo4j", tag_untagged: str | None = None, batch: int = 2000, log=print):
    dataset = json.loads((export / "manifest.json").read_text())["dataset"]
    with driver.session(database=database) as s:
        if tag_untagged:
            s.run("MATCH (n:Entity) WHERE n.dataset IS NULL CALL (n) { SET n.dataset = $d } IN TRANSACTIONS OF 5000 ROWS",
                  d=tag_untagged).consume()
            s.run("MATCH (:Entity)-[r]->(:Entity) WHERE r.dataset IS NULL CALL (r) { SET r.dataset = $d } IN TRANSACTIONS OF 5000 ROWS",
                  d=tag_untagged).consume()
        s.run("MATCH (n:Entity {dataset: $d}) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS", d=dataset).consume()
        s.run("CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE").consume()
        s.run("CREATE INDEX entity_name IF NOT EXISTS FOR (n:Entity) ON (n.name)").consume()
        s.run("CREATE INDEX entity_dataset IF NOT EXISTS FOR (n:Entity) ON (n.dataset)").consume()

        by_kind: dict[str, list] = {}
        for e in _lines(export / "entities.jsonl.xz"):
            e.pop("connected", None)
            by_kind.setdefault(e["kind"], []).append(e)
        nodes = 0
        for kind, items in sorted(by_kind.items()):
            for chunk in _batches(items, batch):
                s.run(f"UNWIND $rows AS x CREATE (n:Entity:{_name(kind.capitalize())}) SET n = x", rows=chunk).consume()
                nodes += len(chunk)

        by_pred: dict[str, list] = {}
        for r in _lines(export / "evidence.jsonl.xz"):
            p = {k: v for k, v in r.items() if k not in ("subject", "object") and v is not None}
            p.update(mark=MARK, pub_mark=MARK, pub_classification=r["classification"], pub_controls=r["controls"], remarked=False)
            by_pred.setdefault(r["predicate"], []).append({"s": r["subject"], "o": r["object"], "p": p})
        rels = 0
        for pred, items in sorted(by_pred.items()):
            for chunk in _batches(items, batch):
                rels += s.run(f"UNWIND $rows AS x MATCH (a:Entity {{id: x.s}}), (b:Entity {{id: x.o}}) "
                              f"CREATE (a)-[r:{_name(pred.upper())}]->(b) SET r = x.p RETURN count(r) AS n", rows=chunk).single()["n"]
    log(f"{dataset}: {nodes} nodes, {rels} relationships in database {database}")
    return {"dataset": dataset, "nodes": nodes, "relationships": rels}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--export", required=True, help="directory written by export_kg_dea.py")
    ap.add_argument("--database", default="neo4j")
    ap.add_argument("--tag-untagged", default=None, metavar="NAME")
    a = ap.parse_args()
    from neo4j import GraphDatabase

    drv = GraphDatabase.driver(os.environ["KG_NEO4J_URI"],
                               auth=(os.environ.get("KG_NEO4J_USER", "neo4j"), os.environ.get("KG_NEO4J_PASSWORD", "")))
    try:
        load(drv, Path(a.export), a.database, a.tag_untagged)
    finally:
        drv.close()
