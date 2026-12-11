"""Keyword search over documents and entity names (SQLite FTS5, BM25 ranking)."""

from __future__ import annotations

import re


def build_index(store, view) -> dict:
    with store.tx() as db:
        db.execute("DELETE FROM doc_fts")
        db.execute("DELETE FROM entity_fts")
        n_docs = 0
        for d in store.documents():
            db.execute("INSERT INTO doc_fts VALUES (?,?,?)", (d["doc_id"], d["title"] or "", d["text"] or ""))
            n_docs += 1
        n_ent = 0
        for node in view.nodes.values():
            if node.get("document"):
                continue
            names = " ".join(dict.fromkeys([node["name"] or "", *node.get("aliases", [])]))
            db.execute("INSERT INTO entity_fts VALUES (?,?,?)", (node["id"], node["type"], names))
            n_ent += 1
    return {"documents": n_docs, "entities": n_ent}


def fts_query(q: str) -> str | None:
    toks = re.findall(r"[\w@.'-]+", q.lower())
    toks = [t.strip(".'-") for t in toks if t.strip(".'-")]
    if not toks:
        return None
    return " ".join(f'"{t}"*' for t in toks)


def search(store, view, q: str, limit: int = 20, types: list[str] | None = None) -> dict:
    fq = fts_query(q)
    if not fq:
        return {"entities": [], "documents": []}
    ents = []
    for r in store.db.execute(
        "SELECT entity_id, type, name, bm25(entity_fts) s FROM entity_fts WHERE entity_fts MATCH ? ORDER BY s LIMIT ?",
        (fq, limit * 3),
    ):
        if types and r["type"] not in types:
            continue
        node = view.nodes.get(r["entity_id"])
        if node:
            ents.append({"id": node["id"], "type": node["type"], "name": node["name"]})
        if len(ents) >= limit:
            break
    docs = []
    for r in store.db.execute(
        """SELECT doc_id, title, snippet(doc_fts, 2, '[', ']', ' … ', 18) snip, bm25(doc_fts) s
           FROM doc_fts WHERE doc_fts MATCH ? ORDER BY s LIMIT ?""",
        (fq, limit),
    ):
        node = view.nodes.get(r["doc_id"], {})
        docs.append({"id": r["doc_id"], "title": r["title"], "snippet": r["snip"],
                     "time": (node.get("props") or {}).get("time")})
    return {"entities": ents, "documents": docs}
