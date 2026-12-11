"""In-memory graph view over the store, with entities merged to their canonical ids."""

from __future__ import annotations

from collections import defaultdict

import networkx as nx


class GraphView:
    def __init__(self, pack, store):
        self.pack, self.store = pack, store
        self.canon = store.canonical_map()
        self.nodes: dict[str, dict] = {}
        for e in store.entities():
            cid = self.canon.get(e["entity_id"], e["entity_id"])
            n = self.nodes.setdefault(cid, {"id": cid, "type": e["type"], "name": e["name"], "props": {}, "aliases": []})
            if e["entity_id"] == cid:
                n["name"] = e["name"]
                n["props"] = {**e["props"], **{k: v for k, v in n["props"].items() if v not in (None, "")}}
            else:
                n["aliases"].append(e["name"])
                for k, v in e["props"].items():
                    if n["props"].get(k) in (None, "") and v not in (None, ""):
                        n["props"][k] = v
        for d in store.documents():
            self.nodes[d["doc_id"]] = {"id": d["doc_id"], "type": d["type"], "name": d["title"] or d["doc_id"],
                                       "props": {"time": d["time"]}, "aliases": [], "document": True}
        for r in store.db.execute("SELECT doc_id, flag FROM flags"):
            if r[0] in self.nodes:
                fl = self.nodes[r[0]]["props"].setdefault("flags", [])
                if r[1] not in fl:
                    fl.append(r[1])
        self.edges_by_type: dict[str, list[dict]] = defaultdict(list)
        for e in store.edges():
            e["src"] = self.canon.get(e["src"], e["src"])
            e["dst"] = self.canon.get(e["dst"], e["dst"])
            if e["src"] == e["dst"]:
                continue
            self.edges_by_type[e["type"]].append(e)
        self._flags = None

    def c(self, x: str) -> str:
        return self.canon.get(x, x)

    def find(self, x: str) -> str:
        """An id, or a name or alias (case-insensitive) when exactly one entity has it."""
        cid = self.c(x)
        if cid in self.nodes:
            return cid
        want = x.strip().lower()
        hits = {n["id"] for n in self.nodes.values() if not n.get("document")
                and want in {(n["name"] or "").lower(), *(a.lower() for a in n["aliases"] if a)}}
        return hits.pop() if len(hits) == 1 else cid

    def nodes_of(self, *types: str) -> list[dict]:
        return [n for n in self.nodes.values() if n["type"] in types]

    def edges(self, *types: str) -> list[dict]:
        out = []
        for t in types:
            out.extend(self.edges_by_type.get(t, []))
        return out

    def flags(self, flag=None) -> list[dict]:
        if self._flags is None:
            self._flags = self.store.flags()
        return [f for f in self._flags if flag is None or f["flag"] == flag]

    def nx(self, node_types=None, edge_types=None, directed=False, weight_prop=None) -> nx.Graph:
        g = nx.DiGraph() if directed else nx.Graph()
        for n in self.nodes.values():
            if node_types is None or n["type"] in node_types:
                g.add_node(n["id"])
        types = edge_types or list(self.edges_by_type)
        for t in types:
            for e in self.edges_by_type.get(t, []):
                if e["src"] in g and e["dst"] in g:
                    w = float(e["props"].get(weight_prop, 1) or 1) if weight_prop else 1.0
                    if g.has_edge(e["src"], e["dst"]):
                        g[e["src"]][e["dst"]]["weight"] += w
                    else:
                        g.add_edge(e["src"], e["dst"], weight=w, type=t)
        return g

    def label(self, node_id: str) -> str:
        n = self.nodes.get(node_id)
        return f"{n['name']}" if n else node_id

    def neighborhood(self, node_id: str, limit: int = 50) -> dict:
        node_id = self.c(node_id)
        edges = []
        for t, lst in self.edges_by_type.items():
            for e in lst:
                if e["src"] == node_id or e["dst"] == node_id:
                    edges.append(e)
        edges.sort(key=lambda e: (e["lane"] != "derived", -(e["props"].get("count") or 0)))
        seen: dict[tuple, dict] = {}
        for e in edges:
            k = (e["type"], e["src"], e["dst"])
            if k in seen:
                seen[k]["n"] += 1
                continue
            seen[k] = {"type": e["type"], "src": e["src"], "dst": e["dst"], "props": e["props"], "lane": e["lane"],
                       "n": 1}
            if len(seen) >= limit:
                break
        ids = {node_id} | {x for e in seen.values() for x in (e["src"], e["dst"])}
        return {"nodes": [self.nodes[i] for i in ids if i in self.nodes], "edges": list(seen.values())}
