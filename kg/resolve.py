"""Entity resolution and derived edges.

Resolution never deletes anything: it writes ``canonical_id`` on each entity and
one ``merges`` row per merge (with the rule that caused it), so a wrong merge can
be traced and undone with an override.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

import yaml
from rapidfuzz.distance import JaroWinkler

from .structured import entity_id
from .text_lane import name_key

LANE = "resolve"


class UnionFind:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def groups(self):
        out = defaultdict(list)
        for x in list(self.parent):
            out[self.find(x)].append(x)
        return out


def _load_yaml(pack, rel):
    if not rel:
        return {}
    with pack.path(rel).open() as f:
        return yaml.safe_load(f) or {}


def _fill(template: str, groups: dict) -> str:
    def sub(m):
        name, *ops = m.group(1).split("|")
        v = groups.get(name.strip(), "") or ""
        for op in ops:
            op = op.strip()
            v = v.title() if op == "title" else v.lower() if op == "lower" else v.upper() if op == "upper" else v
        return v

    return re.sub(r"\{([^{}]+)\}", sub, template)


def derive_entities(pack, store, run_id) -> int:
    n = 0
    for d in pack.resolve.derive_entities:
        rx = re.compile(d.regex, re.IGNORECASE)
        disp = pack.schema_.entities[d.create_type].display
        for ent in store.entities(d.from_type):
            value = ent["key"] if d.field == "key" else ent["props"].get(d.field)
            m = rx.fullmatch(str(value or ""))
            if not m:
                continue
            g = {k: (v or "") for k, v in m.groupdict().items()}
            key = _fill(d.key, g).lower()
            props = {k: _fill(v, g) for k, v in d.props.items()}
            eid = entity_id(d.create_type, key)
            name = props.get(disp) if disp else key
            store.upsert_entity(eid, d.create_type, key, name or key, props, LANE,
                                field=f"derived from {d.from_type}", run_id=run_id)
            exists = store.db.execute(
                "SELECT 1 FROM edges WHERE type=? AND src=? AND dst=?", (d.link, eid, ent["entity_id"])).fetchone()
            if not exists:
                store.add_edge(d.link, eid, ent["entity_id"], LANE, field=f"derived from {d.from_type} {d.field}",
                               run_id=run_id)
            n += 1
    store.db.commit()
    return n


def _split_name(ent, fz):
    p = ent["props"]
    first, last = (p.get(fz.first_field) or ""), (p.get(fz.last_field) or "")
    if not (first and last):
        name = re.sub(r"[^A-Za-z' -]", " ", p.get(fz.name_field) or ent.get("name") or "")
        parts = [t for t in name.split() if len(t) > 1]
        if len(parts) >= 2:
            first, last = parts[0], parts[-1]
    return first.lower().strip(), last.lower().strip()


def resolve(pack, store, run_id, log=print) -> dict:
    stats = Counter()
    with store.tx() as db:
        db.execute("DELETE FROM edges WHERE lane IN ('resolve','derived')")
        db.execute("DELETE FROM entity_sources WHERE lane='resolve'")
        db.execute("DELETE FROM entities WHERE lane='resolve'")
        db.execute("DELETE FROM merges")
        db.execute("UPDATE entities SET canonical_id=NULL")
    stats["derived_entities"] = derive_entities(pack, store, run_id)

    overrides = _load_yaml(pack, pack.resolve.overrides)
    different = {frozenset(p) for p in overrides.get("different", [])}
    uf = UnionFind()
    members: dict[str, set] = defaultdict(set)
    merges = []

    def union(a, b, rule, score=1.0):
        ra, rb = uf.find(a), uf.find(b)
        if ra == rb:
            return
        sa, sb = members[ra] or {ra}, members[rb] or {rb}
        for x in sa:
            for y in sb:
                if frozenset((x, y)) in different:
                    stats["blocked_by_override"] += 1
                    return
        uf.parent[ra] = rb
        members[rb] = sa | sb
        members.pop(ra, None)
        merges.append((a, b, rule, score))
        stats[f"merged_by_{rule}"] += 1

    ents = store.entities()
    by_id = {e["entity_id"]: e for e in ents}
    by_type = defaultdict(list)
    for e in ents:
        uf.find(e["entity_id"])
        members[e["entity_id"]] = {e["entity_id"]}
        by_type[e["type"]].append(e)

    for si in pack.resolve.same_if:
        neigh = defaultdict(list)
        for ed in store.edges(si.shares_neighbor_via):
            if ed["src"] in by_id and by_id[ed["src"]]["type"] == si.type:
                neigh[ed["dst"]].append(ed["src"])
        for _n, lst in neigh.items():
            for other in lst[1:]:
                union(lst[0], other, f"shares_{si.shares_neighbor_via}")

    for t, rel in pack.resolve.aliases.items():
        table = _load_yaml(pack, rel)
        keyed = {name_key(e["name"] or e["key"]): e["entity_id"] for e in by_type.get(t, [])}
        keyed.update({e["key"]: e["entity_id"] for e in by_type.get(t, [])})
        for canonical, aliases in table.items():
            names = [canonical] + list(aliases or [])
            hits = [keyed[name_key(n)] for n in names if name_key(n) in keyed]
            for h in hits[1:]:
                union(hits[0], h, "alias")

    nick = {k.lower(): v.lower() for k, v in (_load_yaml(pack, pack.resolve.nicknames) or {}).items()}
    for fz in pack.resolve.fuzzy:
        blocks = defaultdict(list)
        for e in by_type.get(fz.type, []):
            first, last = _split_name(e, fz)
            if not first or not last or len(first) < 2:
                continue
            blocks[last].append((e["entity_id"], nick.get(first, first), last))
        for _last, items in blocks.items():
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    a, b = items[i], items[j]
                    if a[1] == b[1]:
                        union(a[0], b[0], "name", 1.0)
                        continue
                    score = JaroWinkler.similarity(f"{a[1]} {a[2]}", f"{b[1]} {b[2]}")
                    if score >= fz.threshold:
                        union(a[0], b[0], "fuzzy_name", round(score, 3))

    for a, b in overrides.get("same", []):
        if a in by_id and b in by_id:
            union(a, b, "override")

    edge_count = Counter()
    for r in store.db.execute("SELECT src, COUNT(*) c FROM edges GROUP BY src"):
        edge_count[r[0]] += r[1]
    for r in store.db.execute("SELECT dst, COUNT(*) c FROM edges GROUP BY dst"):
        edge_count[r[0]] += r[1]
    lane_rank = {"structured": 0, "resolve": 1, "text": 2}
    with store.tx() as db:
        for _root, group in uf.groups().items():
            group = [g for g in group if g in by_id]
            if not group:
                continue
            best = sorted(group, key=lambda x: (lane_rank.get(by_id[x]["lane"], 3), -edge_count[x], x))[0]
            for g in group:
                db.execute("UPDATE entities SET canonical_id=? WHERE entity_id=?", (best, g))
        for a, b, rule, score in merges:
            db.execute("INSERT INTO merges VALUES (?,?,?,?)", (a, b, rule, score))
    stats["entities"] = len(by_id)
    stats["canonical_entities"] = store.db.execute(
        "SELECT COUNT(DISTINCT canonical_id) FROM entities").fetchone()[0]
    derive_edges(pack, store, run_id, stats)
    return dict(stats)


def derive_edges(pack, store, run_id, stats):
    """Build each derived relationship by walking its hops over canonical ids."""
    canon = store.canonical_map()
    c = lambda x: canon.get(x, x)  # noqa: E731
    node_type = {}
    for r in store.db.execute("SELECT entity_id, type FROM entities"):
        node_type[r[0]] = r[1]
    for r in store.db.execute("SELECT doc_id, type FROM documents"):
        node_type[r[0]] = r[1]
    doc_types = set(pack.schema_.documents)
    out_adj: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    in_adj: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for ed in store.db.execute("SELECT type, src, dst, valid_from FROM edges WHERE lane != 'derived'"):
        s, d = c(ed[1]), c(ed[2])
        out_adj[ed[0]][s].append((d, ed[3]))
        in_adj[ed[0]][d].append((s, ed[3]))
    for rname, rel in pack.schema_.relationships.items():
        if not rel.derived:
            continue
        starts = [n for n, t in node_type.items() if t in rel.from_types() and c(n) == n]
        ends_ok = set(rel.to_types())
        agg: dict[tuple, dict] = {}
        hops = []
        for h in rel.derived.hops:
            backward = h.startswith("<")
            hops.append((backward, h.strip("<>").split("|")))
        for s in starts:
            frontier = [(s, (), None)]
            for backward, types in hops:
                nxt = []
                adj = in_adj if backward else out_adj
                for node, path, t in frontier:
                    for ty in types:
                        for (m, vf) in adj[ty].get(node, ()):
                            tt = min(x for x in (t, vf) if x) if (t or vf) else None
                            nxt.append((m, path + (m,), tt))
                frontier = nxt
                if not frontier:
                    break
            for end, path, t in frontier:
                if end == s or node_type.get(end) not in ends_ok:
                    continue
                docs = tuple(x for x in path[:-1] if node_type.get(x) in doc_types) or path[:-1]
                key = (s, end) if not rel.derived.undirected else tuple(sorted((s, end)))
                a = agg.setdefault(key, {"sigs": set(), "times": []})
                if docs in a["sigs"]:
                    continue
                a["sigs"].add(docs)
                if t:
                    a["times"].append(t)
        n = 0
        for (s, e), a in agg.items():
            count = len(a["sigs"])
            if count < rel.derived.min_count:
                continue
            props = {}
            times = sorted(a["times"])
            if "count" in rel.derived.aggregate:
                props["count"] = count
            if "first" in rel.derived.aggregate and times:
                props["first"] = times[0]
            if "last" in rel.derived.aggregate and times:
                props["last"] = times[-1]
            if "by_month" in rel.derived.aggregate:
                props["by_month"] = dict(Counter(t[:7] for t in times))
            store.add_edge(rname, s, e, "derived", props=props, valid_from=times[0] if times else None,
                           valid_to=times[-1] if times else None, field=f"derived: {' '.join(rel.derived.hops)}",
                           run_id=run_id)
            n += 1
        stats[f"derived:{rname}"] = n
    store.db.commit()


def explain(store, entity: str) -> list[dict]:
    return [dict(r) for r in store.db.execute(
        "SELECT * FROM merges WHERE from_id=? OR to_id=?", (entity, entity))]

