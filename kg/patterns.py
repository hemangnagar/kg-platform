"""Built-in pattern templates. A pack picks templates and fills in parameters.

Each template states its parameters, checks them against the pack's schema,
and returns rows shaped as {"title", "nodes", "evidence", ...}.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime

import networkx as nx


def _period(ts: str | None, period: str) -> str | None:
    if not ts:
        return None
    if period == "day":
        return ts[:10]
    if period == "month":
        return ts[:7]
    if period == "week":
        d = datetime.fromisoformat(ts[:10])
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    if period == "year":
        return ts[:4]
    raise ValueError(f"unknown period {period}")


class Template:
    name = ""
    required: dict[str, str] = {}  # param -> kind: entity|node|relationship|relationships|flag|prop|any
    optional: dict[str, str] = {}

    def check(self, params: dict, schema) -> list[str]:
        p = []
        for k in self.required:
            if k not in params:
                p.append(f"missing parameter {k}")
        for k in params:
            if k not in self.required and k not in self.optional:
                p.append(f"unknown parameter {k}")
        kinds = {**self.required, **self.optional}
        nodes = schema.node_types()
        for k, v in params.items():
            kind = kinds.get(k)
            vals = v if isinstance(v, list) else [v]
            if kind in ("entity", "node", "nodes"):
                bad = [x for x in vals if x not in nodes]
                if bad:
                    p.append(f"{k}: unknown type {bad}")
            elif kind in ("relationship", "relationships"):
                bad = [x for x in vals if x not in schema.relationships]
                if bad:
                    p.append(f"{k}: unknown relationship {bad}")
            elif kind == "flag":
                bad = [x for x in vals if x not in schema.flags]
                if bad:
                    p.append(f"{k}: unknown flag {bad}")
        return p

    def run(self, view, params: dict) -> list[dict]:
        raise NotImplementedError


class FlaggedDocuments(Template):
    """Documents carrying a flag, optionally inside a date range, with who touched them."""

    name = "flagged_documents"
    required = {"flag": "flag"}
    optional = {"date_from": "any", "date_to": "any", "people_via": "relationships", "limit": "any"}

    def run(self, view, p):
        rows = []
        by_doc = defaultdict(list)
        for f in view.flags(p["flag"]):
            by_doc[f["doc_id"]].append(f)
        via = p.get("people_via") or []
        touch = defaultdict(set)
        for e in view.edges(*via):
            for a, b in ((e["src"], e["dst"]), (e["dst"], e["src"])):
                if b in by_doc:
                    touch[b].add(a)
        for doc_id, fl in by_doc.items():
            node = view.nodes.get(doc_id, {})
            t = (node.get("props") or {}).get("time") or ""
            if p.get("date_from") and t and t < str(p["date_from"]):
                continue
            if p.get("date_to") and t and t > str(p["date_to"]) + "~":
                continue
            who = sorted(touch.get(doc_id, ()))
            rows.append({
                "title": node.get("name") or doc_id,
                "doc_id": doc_id,
                "time": t,
                "quote": fl[0]["quote"],
                "nodes": [doc_id, *who],
                "people": [view.label(w) for w in who],
                "evidence": [{"doc_id": doc_id, "quote": f["quote"], "start": f["start"], "end": f["end"]} for f in fl],
            })
        rows.sort(key=lambda r: r["time"] or "")
        return rows[: int(p.get("limit", 200))]


class BridgeNodes(Template):
    """Nodes that sit between groups: highest betweenness centrality."""

    name = "bridge_nodes"
    required = {"node_type": "node", "edge_types": "relationships"}
    optional = {"top": "any", "sample": "any"}

    def run(self, view, p):
        types = p["node_type"] if isinstance(p["node_type"], list) else [p["node_type"]]
        g = view.nx(node_types=set(types), edge_types=p["edge_types"])
        g.remove_nodes_from([n for n, d in dict(g.degree()).items() if d == 0])
        if g.number_of_nodes() < 3:
            return []
        k = min(int(p.get("sample", 500)), g.number_of_nodes())
        bc = nx.betweenness_centrality(g, k=k if k < g.number_of_nodes() else None, seed=7)
        top = sorted(bc.items(), key=lambda x: -x[1])[: int(p.get("top", 20))]
        rows = []
        for node, score in top:
            if score <= 0:
                continue
            rows.append({"title": view.label(node), "nodes": [node], "score": round(score, 5),
                         "degree": g.degree(node), "evidence": []})
        return rows


class Burst(Template):
    """Periods where activity jumps well above a group's usual level."""

    name = "burst"
    required = {"edge_type": "relationship"}
    optional = {"group": "any", "measure": "any", "period": "any", "factor": "any", "min_value": "any",
                "top": "any"}

    def run(self, view, p):
        group = p.get("group", "source")
        measure = p.get("measure", "count")
        period = p.get("period", "month")
        series: dict[str, Counter] = defaultdict(Counter)
        for e in view.edges(p["edge_type"]):
            key = e["src"] if group == "source" else e["dst"] if group == "target" else f"{e['src']}|{e['dst']}"
            bm = e["props"].get("by_month")
            if bm and period == "month" and measure == "count":
                for m, c in bm.items():
                    series[key][m] += c
                continue
            per = _period(e["valid_from"], period)
            if not per:
                continue
            if measure == "count":
                series[key][per] += 1
            elif measure.startswith("sum:"):
                series[key][per] += float(e["props"].get(measure[4:]) or 0)
        factor, min_value = float(p.get("factor", 3)), float(p.get("min_value", 5))
        rows = []
        for key, cnt in series.items():
            if len(cnt) < 3:
                continue
            for per, v in cnt.items():
                others = [x for k2, x in cnt.items() if k2 != per]
                base = statistics.median(others) if others else 0
                if v >= min_value and v >= factor * max(base, 1e-9):
                    nodes = key.split("|")
                    rows.append({
                        "title": " / ".join(view.label(n) for n in nodes) + f" in {per}",
                        "nodes": nodes, "period": per, "value": round(v, 2), "baseline": round(base, 2),
                        "ratio": round(v / base, 1) if base else None, "evidence": [],
                    })
        rows.sort(key=lambda r: (-(r["ratio"] or 1e9), -r["value"]))
        return rows[: int(p.get("top", 50))]


class SharedIdentifier(Template):
    """Identifiers (an address, an account, a phone) shared by several distinct entities."""

    name = "shared_identifier"
    required = {"entity_type": "entity", "identifier_types": "nodes", "via": "relationships"}
    optional = {"min_entities": "any"}

    def run(self, view, p):
        ids = set(p["identifier_types"] if isinstance(p["identifier_types"], list) else [p["identifier_types"]])
        holders: dict[str, set] = defaultdict(set)
        for e in view.edges(*p["via"]):
            for a, b in ((e["src"], e["dst"]), (e["dst"], e["src"])):
                if view.nodes.get(a, {}).get("type") == p["entity_type"] and view.nodes.get(b, {}).get("type") in ids:
                    holders[b].add(a)
        rows = []
        for ident, ents in holders.items():
            if len(ents) >= int(p.get("min_entities", 2)):
                ents = sorted(ents)
                rows.append({
                    "title": f"{view.label(ident)} shared by {len(ents)}",
                    "identifier": ident, "identifier_type": view.nodes[ident]["type"],
                    "nodes": [ident, *ents], "entities": [view.label(x) for x in ents], "evidence": [],
                })
        rows.sort(key=lambda r: -len(r["nodes"]))
        return rows


class OverLimit(Template):
    """Entities whose count of distinct targets in a period goes over a limit stored on the entity."""

    name = "over_limit"
    required = {"entity_type": "entity", "limit_prop": "prop", "edge_type": "relationship"}
    optional = {"period": "any", "top": "any"}

    def run(self, view, p):
        period = p.get("period", "day")
        per: dict[tuple, set] = defaultdict(set)
        for e in view.edges(p["edge_type"]):
            if view.nodes.get(e["src"], {}).get("type") != p["entity_type"]:
                continue
            k = _period(e["valid_from"], period)
            if k:
                per[(e["src"], k)].add(e["dst"])
        worst: dict[str, dict] = {}
        for (ent, k), targets in per.items():
            limit = view.nodes[ent]["props"].get(p["limit_prop"])
            if limit in (None, ""):
                continue
            n = len(targets)
            if n > float(limit):
                w = worst.setdefault(ent, {"periods": 0, "max": 0, "max_period": None})
                w["periods"] += 1
                if n > w["max"]:
                    w["max"], w["max_period"] = n, k
        rows = []
        for ent, w in worst.items():
            limit = view.nodes[ent]["props"].get(p["limit_prop"])
            rows.append({"title": f"{view.label(ent)}: {w['max']} vs limit {limit}", "nodes": [ent],
                         "limit": limit, "max": w["max"], "worst_period": w["max_period"],
                         "periods_over": w["periods"], "evidence": []})
        rows.sort(key=lambda r: -r["periods_over"])
        return rows[: int(p.get("top", 100))]


class DuplicateClaim(Template):
    """The same target claimed by more than one source in the same period."""

    name = "duplicate_claim"
    required = {"edge_type": "relationship"}
    optional = {"period": "any", "top": "any"}

    def run(self, view, p):
        period = p.get("period", "day")
        per: dict[tuple, set] = defaultdict(set)
        docs: dict[tuple, list] = defaultdict(list)
        for e in view.edges(p["edge_type"]):
            k = _period(e["valid_from"], period)
            if k:
                per[(e["dst"], k)].add(e["src"])
                docs[(e["dst"], k)].append(e["doc_id"])
        by_target: dict[str, list] = defaultdict(list)
        for (tgt, k), srcs in per.items():
            if len(srcs) > 1:
                by_target[tgt].append((k, sorted(srcs)))
        rows = []
        for tgt, hits in by_target.items():
            srcs = sorted({s for _, ss in hits for s in ss})
            rows.append({"title": f"{view.label(tgt)} claimed by {len(srcs)} on {len(hits)} {period}(s)",
                         "nodes": [tgt, *srcs], "periods": [h[0] for h in hits][:20],
                         "sources": [view.label(s) for s in srcs],
                         "evidence": [{"doc_id": d} for h in hits[:3] for d in docs[(tgt, h[0])][:2]]})
        rows.sort(key=lambda r: -len(r["periods"]))
        return rows[: int(p.get("top", 100))]


class EdgeOutsideWindow(Template):
    """Edges dated before an entity's start or after its end (e.g. activity after closing)."""

    name = "edge_outside_window"
    required = {"entity_type": "entity", "edge_type": "relationship"}
    optional = {"start_prop": "prop", "end_prop": "prop", "side": "any"}

    def run(self, view, p):
        side = p.get("side", "source")
        bad: dict[str, list] = defaultdict(list)
        for e in view.edges(p["edge_type"]):
            ent = e["src"] if side == "source" else e["dst"]
            n = view.nodes.get(ent)
            if not n or n["type"] != p["entity_type"] or not e["valid_from"]:
                continue
            day = e["valid_from"][:10]
            start = n["props"].get(p.get("start_prop")) if p.get("start_prop") else None
            end = n["props"].get(p.get("end_prop")) if p.get("end_prop") else None
            if (start and day < str(start)[:10]) or (end and day > str(end)[:10]):
                bad[ent].append(e)
        rows = []
        for ent, es in bad.items():
            n = view.nodes[ent]
            rows.append({"title": f"{view.label(ent)}: {len(es)} outside its dates", "nodes": [ent],
                         "count": len(es), "first": min(e["valid_from"] for e in es)[:10],
                         "last": max(e["valid_from"] for e in es)[:10],
                         "window": [n["props"].get(p.get("start_prop")), n["props"].get(p.get("end_prop"))],
                         "evidence": [{"doc_id": e["doc_id"]} for e in es[:3]]})
        rows.sort(key=lambda r: -r["count"])
        return rows


class PathBetween(Template):
    """Shortest paths between two named nodes."""

    name = "path_between"
    required = {"a": "any", "b": "any"}
    optional = {"edge_types": "relationships", "max_hops": "any"}

    def run(self, view, p):
        g = view.nx(edge_types=p.get("edge_types"))
        a, b = view.find(p["a"]), view.find(p["b"])
        if a not in g or b not in g:
            return []
        try:
            paths = list(nx.all_shortest_paths(g, a, b))
        except nx.NetworkXNoPath:
            return []
        rows = []
        for path in paths[:10]:
            if len(path) - 1 > int(p.get("max_hops", 4)):
                continue
            rows.append({"title": " -> ".join(view.label(x) for x in path), "nodes": path, "hops": len(path) - 1,
                         "evidence": []})
        return rows


class Communities(Template):
    """Groups of tightly linked nodes (Louvain), largest first."""

    name = "community_outliers"
    required = {"node_type": "node", "edge_types": "relationships"}
    optional = {"top": "any", "min_size": "any", "weight_prop": "prop"}

    def run(self, view, p):
        types = p["node_type"] if isinstance(p["node_type"], list) else [p["node_type"]]
        g = view.nx(node_types=set(types), edge_types=p["edge_types"], weight_prop=p.get("weight_prop"))
        g.remove_nodes_from([n for n, d in dict(g.degree()).items() if d == 0])
        if g.number_of_nodes() < 3:
            return []
        comms = nx.community.louvain_communities(g, weight="weight", seed=7)
        rows = []
        for i, c in enumerate(sorted(comms, key=len, reverse=True)):
            if len(c) < int(p.get("min_size", 3)):
                continue
            sub = g.subgraph(c)
            central = sorted(c, key=lambda n: -sub.degree(n))[:8]
            outside = sum(1 for n in c for m in g.neighbors(n) if m not in c)
            rows.append({"title": f"Group {i + 1}: {len(c)} members around {view.label(central[0])}",
                         "nodes": central, "size": len(c), "members": [view.label(n) for n in central],
                         "links_outside": outside, "evidence": []})
        return rows[: int(p.get("top", 15))]


TEMPLATES: dict[str, Template] = {t.name: t for t in (
    FlaggedDocuments(), BridgeNodes(), Burst(), SharedIdentifier(), OverLimit(), DuplicateClaim(),
    EdgeOutsideWindow(), PathBetween(), Communities(),
)}


def run_patterns(pack, store, view, run_id, neo=None, log=print) -> dict:
    summary = {}
    for pat in pack.patterns:
        if pat.template:
            try:
                rows = TEMPLATES[pat.template].run(view, pat.params)
                status = "ok"
            except Exception as e:  # noqa: BLE001 - a broken pattern shouldn't stop the others
                rows, status = [], f"error: {e}"
        elif neo is None:
            rows, status = [], "skipped: needs Neo4j (set KG_NEO4J_URI)"
        else:
            try:
                rows = [{"title": " / ".join(str(v) for v in r.values())[:200], "nodes": [], "evidence": [], **r}
                        for r in neo.query(pat.cypher)]
                status = "ok"
            except Exception as e:  # noqa: BLE001
                rows, status = [], f"error: {e}"
        store.replace_findings(pat.name, rows, run_id)
        summary[pat.name] = {"status": status, "rows": len(rows), "description": pat.description}
        log(f"  {pat.name}: {status}, {len(rows)} rows")
    return summary
