"""Optional Neo4j mirror. Set KG_NEO4J_URI (and KG_NEO4J_USER / KG_NEO4J_PASSWORD) to use it.

Neo4j Community has one database, so it holds one pack at a time: loading a
pack clears what was there. Search and the screen read SQLite, not Neo4j.
"""

from __future__ import annotations

import json
import os
import re

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def enabled() -> bool:
    return bool(os.environ.get("KG_NEO4J_URI"))


def _q(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"type name {name!r} can't be used as a Neo4j label")
    return f"`{name}`"


class Neo:
    def __init__(self):
        from neo4j import GraphDatabase

        self.driver = GraphDatabase.driver(
            os.environ["KG_NEO4J_URI"],
            auth=(os.environ.get("KG_NEO4J_USER", "neo4j"), os.environ.get("KG_NEO4J_PASSWORD", "neo4j")),
        )

    def close(self):
        self.driver.close()

    def query(self, cypher: str, timeout: float = 30.0, limit: int = 500, **params) -> list[dict]:
        with self.driver.session() as s:
            result = s.run(cypher, timeout=timeout, **params)
            out = []
            for rec in result:
                out.append({k: _plain(v) for k, v in rec.items()})
                if len(out) >= limit:
                    break
            return out

    def load(self, pack, view, batch: int = 2000, log=print) -> dict:
        with self.driver.session() as s:
            s.run("MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
            for t in sorted(pack.schema_.node_types()):
                s.run(f"CREATE INDEX IF NOT EXISTS FOR (n:{_q(t)}) ON (n.id)").consume()
            by_type: dict[str, list] = {}
            for n in view.nodes.values():
                props = {k: _scalar(v) for k, v in (n.get("props") or {}).items()}
                by_type.setdefault(n["type"], []).append({"id": n["id"], "name": n["name"], **props})
            nodes = 0
            for t, rows in by_type.items():
                for i in range(0, len(rows), batch):
                    s.run(f"UNWIND $rows AS r CREATE (n:{_q(t)}) SET n = r", rows=rows[i : i + batch]).consume()
                nodes += len(rows)
            edges = 0
            for t, lst in view.edges_by_type.items():
                groups: dict[tuple, list] = {}
                for e in lst:
                    st = view.nodes.get(e["src"], {}).get("type")
                    dt = view.nodes.get(e["dst"], {}).get("type")
                    if not st or not dt:
                        continue
                    groups.setdefault((st, dt), []).append({
                        "s": e["src"], "d": e["dst"],
                        "p": {**{k: _scalar(v) for k, v in e["props"].items()}, "lane": e["lane"],
                              "doc_id": e["doc_id"], "valid_from": e["valid_from"], "valid_to": e["valid_to"],
                              "quote": e["quote"]}})
                for (st, dt), rows in groups.items():
                    for i in range(0, len(rows), batch):
                        s.run(
                            f"UNWIND $rows AS r MATCH (a:{_q(st)} {{id: r.s}}) MATCH (b:{_q(dt)} {{id: r.d}}) "
                            f"CREATE (a)-[x:{_q(t)}]->(b) SET x = r.p",
                            rows=rows[i : i + batch],
                        ).consume()
                    edges += len(rows)
        log(f"  Neo4j: {nodes} nodes, {edges} edges")
        return {"nodes": nodes, "edges": edges}


def _scalar(v):
    if isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v):
        return v
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return v


def _plain(v):
    if hasattr(v, "items"):
        return dict(v.items())
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v
