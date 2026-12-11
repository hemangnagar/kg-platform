"""SQLite store: one file per pack holds documents, facts, provenance, spend."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, stage TEXT, started REAL, finished REAL, info TEXT
);
CREATE TABLE IF NOT EXISTS documents (
  doc_id TEXT PRIMARY KEY, type TEXT NOT NULL, source TEXT NOT NULL,
  title TEXT, text TEXT, time TEXT, fields TEXT, content_hash TEXT
);
CREATE INDEX IF NOT EXISTS documents_hash ON documents(content_hash);
CREATE TABLE IF NOT EXISTS entities (
  entity_id TEXT PRIMARY KEY, type TEXT NOT NULL, key TEXT NOT NULL,
  name TEXT, props TEXT, lane TEXT NOT NULL, canonical_id TEXT
);
CREATE INDEX IF NOT EXISTS entities_type ON entities(type);
CREATE TABLE IF NOT EXISTS entity_sources (
  entity_id TEXT, doc_id TEXT, lane TEXT, field TEXT, quote TEXT, start INT, end INT, run_id TEXT
);
CREATE INDEX IF NOT EXISTS entity_sources_e ON entity_sources(entity_id);
CREATE TABLE IF NOT EXISTS edges (
  edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL, props TEXT,
  valid_from TEXT, valid_to TEXT,
  doc_id TEXT, lane TEXT NOT NULL, field TEXT, quote TEXT, start INT, end INT, run_id TEXT
);
CREATE INDEX IF NOT EXISTS edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS edges_type ON edges(type);
CREATE TABLE IF NOT EXISTS flags (
  doc_id TEXT, flag TEXT, quote TEXT, start INT, end INT, run_id TEXT
);
CREATE INDEX IF NOT EXISTS flags_flag ON flags(flag);
CREATE TABLE IF NOT EXISTS rejected (
  doc_id TEXT, kind TEXT, reason TEXT, payload TEXT, run_id TEXT
);
CREATE TABLE IF NOT EXISTS extracted (
  doc_id TEXT PRIMARY KEY, status TEXT, run_id TEXT, prompt_version TEXT
);
CREATE TABLE IF NOT EXISTS merges (
  from_id TEXT, to_id TEXT, rule TEXT, score REAL
);
CREATE TABLE IF NOT EXISTS llm_cache (
  key TEXT PRIMARY KEY, response TEXT, usage TEXT, created REAL
);
CREATE TABLE IF NOT EXISTS spend (
  run_id TEXT, provider TEXT, model TEXT, kind TEXT,
  input_tokens INT, cache_read_tokens INT, cache_write_tokens INT, output_tokens INT,
  cost_usd REAL, reserved_usd REAL, created REAL
);
CREATE TABLE IF NOT EXISTS findings (
  pattern TEXT, rank INT, title TEXT, payload TEXT, run_id TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5(doc_id UNINDEXED, title, text);
CREATE VIRTUAL TABLE IF NOT EXISTS entity_fts USING fts5(entity_id UNINDEXED, type UNINDEXED, name);
"""


def store_path(pack_name: str) -> Path:
    base = Path(os.environ.get("KG_STATE_DIR", "state"))
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{pack_name}.sqlite"


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    @classmethod
    def for_pack(cls, pack_name: str) -> "Store":
        return cls(store_path(pack_name))

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self):
        try:
            yield self.db
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    # ---- runs
    def start_run(self, stage: str, info: dict | None = None) -> str:
        run_id = f"{stage}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        self.db.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?)", (run_id, stage, time.time(), None, json.dumps(info or {}))
        )
        self.db.commit()
        return run_id

    def finish_run(self, run_id: str, info: dict | None = None):
        self.db.execute(
            "UPDATE runs SET finished=?, info=COALESCE(?, info) WHERE run_id=?",
            (time.time(), json.dumps(info) if info is not None else None, run_id),
        )
        self.db.commit()

    # ---- clearing
    def clear_lane(self, lane: str):
        with self.tx() as db:
            db.execute("DELETE FROM edges WHERE lane=?", (lane,))
            db.execute("DELETE FROM entity_sources WHERE lane=?", (lane,))
            db.execute(
                "DELETE FROM entities WHERE lane=? AND entity_id NOT IN (SELECT entity_id FROM entity_sources)",
                (lane,),
            )
            if lane == "text":
                db.execute("DELETE FROM flags")
                db.execute("DELETE FROM rejected")
                db.execute("DELETE FROM extracted")

    def clear_all_facts(self):
        with self.tx() as db:
            for t in ("documents", "entities", "entity_sources", "edges", "flags", "rejected", "merges",
                      "findings", "extracted", "doc_fts", "entity_fts"):
                db.execute(f"DELETE FROM {t}")

    # ---- documents
    def upsert_document(self, doc: dict):
        self.db.execute(
            """INSERT INTO documents VALUES (:doc_id,:type,:source,:title,:text,:time,:fields,:content_hash)
               ON CONFLICT(doc_id) DO UPDATE SET title=excluded.title, text=excluded.text,
               time=excluded.time, fields=excluded.fields, content_hash=excluded.content_hash""",
            {**doc, "fields": json.dumps(doc.get("fields") or {})},
        )

    def document(self, doc_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        return _doc(r) if r else None

    def documents(self, source: str | None = None, ids: list[str] | None = None):
        if ids is not None:
            out = []
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                q = f"SELECT * FROM documents WHERE doc_id IN ({','.join('?' * len(chunk))})"
                out.extend(_doc(r) for r in self.db.execute(q, chunk))
            return out
        if source:
            return [_doc(r) for r in self.db.execute("SELECT * FROM documents WHERE source=? ORDER BY doc_id", (source,))]
        return [_doc(r) for r in self.db.execute("SELECT * FROM documents ORDER BY doc_id")]

    # ---- entities
    def upsert_entity(self, entity_id, type_, key, name, props, lane, doc_id=None, field=None, quote=None,
                      start=None, end=None, run_id=None):
        row = self.db.execute("SELECT props, name FROM entities WHERE entity_id=?", (entity_id,)).fetchone()
        if row:
            merged = json.loads(row["props"] or "{}")
            for k, v in (props or {}).items():
                if v not in (None, "") and merged.get(k) in (None, ""):
                    merged[k] = v
            self.db.execute(
                "UPDATE entities SET props=?, name=COALESCE(name, ?) WHERE entity_id=?",
                (json.dumps(merged), name, entity_id),
            )
        else:
            self.db.execute(
                "INSERT INTO entities VALUES (?,?,?,?,?,?,NULL)",
                (entity_id, type_, key, name, json.dumps(props or {}), lane),
            )
        if doc_id or field:
            self.db.execute(
                "INSERT INTO entity_sources VALUES (?,?,?,?,?,?,?,?)",
                (entity_id, doc_id, lane, field, quote, start, end, run_id),
            )

    def entity(self, entity_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM entities WHERE entity_id=?", (entity_id,)).fetchone()
        return _ent(r) if r else None

    def entities(self, type_: str | None = None):
        if type_:
            rows = self.db.execute("SELECT * FROM entities WHERE type=?", (type_,))
        else:
            rows = self.db.execute("SELECT * FROM entities")
        return [_ent(r) for r in rows]

    def canonical_map(self) -> dict[str, str]:
        return {
            r["entity_id"]: r["canonical_id"]
            for r in self.db.execute("SELECT entity_id, canonical_id FROM entities WHERE canonical_id IS NOT NULL")
        }

    # ---- edges
    def add_edge(self, type_, src, dst, lane, props=None, valid_from=None, valid_to=None, doc_id=None,
                 field=None, quote=None, start=None, end=None, run_id=None):
        self.db.execute(
            """INSERT INTO edges(type,src,dst,props,valid_from,valid_to,doc_id,lane,field,quote,start,end,run_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (type_, src, dst, json.dumps(props or {}), valid_from, valid_to, doc_id, lane, field, quote, start,
             end, run_id),
        )

    def edges(self, type_: str | None = None):
        q = "SELECT * FROM edges" + (" WHERE type=?" if type_ else "")
        return [_edge(r) for r in self.db.execute(q, (type_,) if type_ else ())]

    # ---- flags / rejects
    def add_flag(self, doc_id, flag, quote, start, end, run_id):
        self.db.execute("INSERT INTO flags VALUES (?,?,?,?,?,?)", (doc_id, flag, quote, start, end, run_id))

    def flags(self, flag: str | None = None):
        q = "SELECT * FROM flags" + (" WHERE flag=?" if flag else "")
        return [dict(r) for r in self.db.execute(q, (flag,) if flag else ())]

    def reject(self, doc_id, kind, reason, payload, run_id):
        self.db.execute(
            "INSERT INTO rejected VALUES (?,?,?,?,?)", (doc_id, kind, reason, json.dumps(payload), run_id)
        )

    # ---- llm cache
    def cache_get(self, key: str):
        r = self.db.execute("SELECT response, usage FROM llm_cache WHERE key=?", (key,)).fetchone()
        return (json.loads(r["response"]), json.loads(r["usage"])) if r else None

    def cache_put(self, key: str, response, usage):
        self.db.execute(
            "INSERT OR REPLACE INTO llm_cache VALUES (?,?,?,?)",
            (key, json.dumps(response), json.dumps(usage), time.time()),
        )
        self.db.commit()

    # ---- spend
    def record_spend(self, run_id, provider, model, kind, usage: dict, cost: float, reserved: float = 0.0):
        self.db.execute(
            "INSERT INTO spend VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, provider, model, kind, usage.get("input_tokens", 0), usage.get("cache_read_input_tokens", 0),
             usage.get("cache_creation_input_tokens", 0), usage.get("output_tokens", 0), cost, reserved,
             time.time()),
        )
        self.db.commit()

    def total_spend(self) -> float:
        r = self.db.execute("SELECT COALESCE(SUM(cost_usd),0) AS c FROM spend").fetchone()
        return float(r["c"])

    def spend_summary(self):
        return [dict(r) for r in self.db.execute(
            """SELECT provider, model, kind, COUNT(*) n, SUM(input_tokens) input_tokens,
               SUM(cache_read_tokens) cache_read_tokens, SUM(output_tokens) output_tokens, SUM(cost_usd) cost_usd
               FROM spend GROUP BY provider, model, kind""")]

    # ---- findings
    def replace_findings(self, pattern: str, rows: list[dict], run_id: str):
        with self.tx() as db:
            db.execute("DELETE FROM findings WHERE pattern=?", (pattern,))
            for i, row in enumerate(rows):
                db.execute(
                    "INSERT INTO findings VALUES (?,?,?,?,?)",
                    (pattern, i + 1, row.get("title", ""), json.dumps(row, default=str), run_id),
                )

    def findings(self, pattern: str | None = None):
        q = "SELECT * FROM findings" + (" WHERE pattern=?" if pattern else "") + " ORDER BY pattern, rank"
        out = []
        for r in self.db.execute(q, (pattern,) if pattern else ()):
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    # ---- counts
    def counts(self) -> dict:
        c = {}
        for t in ("documents", "entities", "edges", "flags", "rejected", "merges"):
            c[t] = self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        c["entities_by_type"] = {
            r[0]: r[1] for r in self.db.execute("SELECT type, COUNT(*) FROM entities GROUP BY type ORDER BY 2 DESC")
        }
        c["edges_by_type"] = {
            r[0]: r[1] for r in self.db.execute("SELECT type, COUNT(*) FROM edges GROUP BY type ORDER BY 2 DESC")
        }
        c["edges_by_lane"] = {r[0]: r[1] for r in self.db.execute("SELECT lane, COUNT(*) FROM edges GROUP BY lane")}
        c["flags_by_flag"] = {r[0]: r[1] for r in self.db.execute("SELECT flag, COUNT(*) FROM flags GROUP BY flag")}
        c["extracted"] = {r[0]: r[1] for r in self.db.execute("SELECT status, COUNT(*) FROM extracted GROUP BY status")}
        return c


def _doc(r):
    d = dict(r)
    d["fields"] = json.loads(d["fields"] or "{}")
    return d


def _ent(r):
    d = dict(r)
    d["props"] = json.loads(d["props"] or "{}")
    return d


def _edge(r):
    d = dict(r)
    d["props"] = json.loads(d["props"] or "{}")
    return d
