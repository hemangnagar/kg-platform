"""The search screen: one page that works for any pack."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from .graph import GraphView
from .patterns import TEMPLATES
from .search import search
from .store import Store

STATIC = Path(__file__).parent / "static"


def create_app(pack, store: Store | None = None) -> FastAPI:
    store = store or Store.for_pack(pack.name)
    state = {"view": GraphView(pack, store)}
    app = FastAPI(title=f"kg: {pack.meta.title}")

    def view() -> GraphView:
        return state["view"]

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/meta")
    def meta():
        c = store.counts()
        return {"name": pack.name, "title": pack.views.title or pack.meta.title, "synthetic": pack.meta.synthetic,
                "colors": pack.views.colors, "search_types": pack.views.search_types,
                "counts": {k: c[k] for k in ("documents", "entities", "edges", "flags")},
                "entities_by_type": c["entities_by_type"], "spent_usd": round(store.total_spend(), 4)}

    @app.post("/api/reload")
    def reload():
        state["view"] = GraphView(pack, store)
        return {"ok": True}

    @app.get("/api/search")
    def do_search(q: str, limit: int = 20):
        return search(store, view(), q, limit=limit, types=pack.views.search_types or None)

    @app.get("/api/entity/{entity_id:path}")
    def entity(entity_id: str):
        v = view()
        cid = v.c(entity_id)
        node = v.nodes.get(cid)
        if not node:
            raise HTTPException(404, "not found")
        members = [r[0] for r in store.db.execute("SELECT entity_id FROM entities WHERE canonical_id=?", (cid,))]
        members = members or [cid]
        q = f"SELECT * FROM entity_sources WHERE entity_id IN ({','.join('?' * len(members))}) LIMIT 50"
        sources = [dict(r) for r in store.db.execute(q, members)]
        mq = f"SELECT * FROM merges WHERE from_id IN ({','.join('?' * len(members))}) OR to_id IN ({','.join('?' * len(members))})"
        merges = [dict(r) for r in store.db.execute(mq, members + members)]
        return {"node": node, "members": members, "sources": sources, "merges": merges,
                "graph": v.neighborhood(cid, limit=pack.views.entity_page_edges)}

    @app.get("/api/document/{doc_id:path}")
    def document(doc_id: str):
        d = store.document(doc_id)
        if not d:
            raise HTTPException(404, "not found")
        marks = [dict(r) for r in store.db.execute(
            "SELECT 'flag' kind, flag label, quote, start, end FROM flags WHERE doc_id=?", (doc_id,))]
        marks += [dict(r) for r in store.db.execute(
            "SELECT 'fact' kind, type label, quote, start, end FROM edges WHERE doc_id=? AND lane='text'", (doc_id,))]
        marks += [dict(r) for r in store.db.execute(
            "SELECT 'entity' kind, e.type label, s.quote, s.start, s.end FROM entity_sources s "
            "JOIN entities e ON e.entity_id=s.entity_id WHERE s.doc_id=? AND s.lane='text'", (doc_id,))]
        rejected = [dict(r) for r in store.db.execute("SELECT kind, reason, payload FROM rejected WHERE doc_id=?",
                                                      (doc_id,))]
        return {"document": d, "marks": marks, "rejected": rejected, "graph": view().neighborhood(doc_id, limit=30)}

    @app.get("/api/findings")
    def findings():
        out = []
        for pat in pack.patterns:
            rows = store.findings(pat.name)
            out.append({"name": pat.name, "description": pat.description,
                        "kind": pat.template or "cypher", "rows": [r["payload"] for r in rows[:50]],
                        "total": len(rows)})
        return out

    @app.get("/api/path")
    def path(a: str, b: str, max_hops: int = 4):
        return TEMPLATES["path_between"].run(view(), {"a": a, "b": b, "max_hops": max_hops})

    return app
