"""Stages wired together: ingest, extract, resolve, index, load, patterns, check, report."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from pathlib import Path

from . import neo as neo_mod
from .graph import GraphView
from .patterns import TEMPLATES, run_patterns
from .providers import BATCH_DISCOUNT, BudgetExceeded, SpendGuard, make_provider, price_of, rough_tokens
from .resolve import resolve
from .search import build_index, search
from .store import Store
from .structured import ingest
from .text_lane import build_requests, pending_docs, run_text_lane


def estimate_text_cost(model: str, reqs, out_tokens_per_doc: int, batch: bool = True) -> dict:
    p = price_of(model)
    m = BATCH_DISCOUNT if batch else 1.0
    n_docs = sum(len(r.doc_ids) for r in reqs)
    sys_t = rough_tokens(reqs[0].system) if reqs else 0
    user_t = sum(rough_tokens(r.user) for r in reqs)
    out_t = out_tokens_per_doc * n_docs
    cache = sys_t * p["cache_write"] + max(0, len(reqs) - 1) * sys_t * p["cache_read"]
    cost = (cache + user_t * p["input"] + out_t * p["output"]) * m / 1_000_000
    nocache = (len(reqs) * sys_t * p["input"] + user_t * p["input"] + out_t * p["output"]) * m / 1_000_000
    return {"model": model, "documents": n_docs, "requests": len(reqs), "system_tokens": sys_t,
            "input_tokens": user_t, "output_tokens": out_t, "batch": batch,
            "cost_usd": round(cost, 4), "cost_if_cache_misses_usd": round(nocache, 4),
            "per_document_usd": round(cost / n_docs, 6) if n_docs else 0}


def stage_extract(pack, store, provider_kind: str, log=print, limit: int | None = None, docs=None) -> dict:
    if not pack.extract.enabled:
        return {"skipped": "text lane disabled in extract.yaml"}
    provider = make_provider(provider_kind, pack)
    run_id = store.start_run("extract", {"provider": provider_kind})
    guard = SpendGuard(store, pack.meta.cost.spend_cap_usd, run_id) if provider.paid else None
    docs = docs if docs is not None else pending_docs(pack, store, limit)
    log(f"extract: {len(docs)} documents with provider {provider_kind}")
    stats = run_text_lane(pack, store, provider, run_id, docs, guard, log=log)
    store.finish_run(run_id, stats)
    return stats


def stage_resolve(pack, store, log=print) -> dict:
    run_id = store.start_run("resolve")
    stats = resolve(pack, store, run_id, log=log)
    store.finish_run(run_id, stats)
    log(f"resolve: {stats.get('entities')} entities -> {stats.get('canonical_entities')} after merging")
    return stats


def stage_graph(pack, store, log=print) -> tuple[GraphView, dict]:
    view = GraphView(pack, store)
    idx = build_index(store, view)
    log(f"index: {idx['documents']} documents, {idx['entities']} entities searchable")
    loaded = {}
    if neo_mod.enabled():
        try:
            neo = neo_mod.Neo()
            loaded = neo.load(pack, view, log=log)
            neo.close()
        except Exception as e:  # noqa: BLE001 - Neo4j is optional
            loaded = {"error": str(e)}
            log(f"  Neo4j load failed: {e}")
    return view, {"index": idx, "neo4j": loaded}


def stage_patterns(pack, store, view, log=print) -> dict:
    run_id = store.start_run("patterns")
    neo = None
    if neo_mod.enabled() and any(p.cypher for p in pack.patterns):
        try:
            neo = neo_mod.Neo()
        except Exception as e:  # noqa: BLE001
            log(f"  Neo4j not reachable: {e}")
    summary = run_patterns(pack, store, view, run_id, neo=neo, log=log)
    if neo:
        neo.close()
    store.finish_run(run_id, summary)
    return summary


def check_golden(pack, store, view) -> list[dict]:
    out = []
    labels = {n["id"]: (n["name"] or "").lower() for n in view.nodes.values()}

    def matches(expected: str, node_ids) -> bool:
        e = view.c(expected)
        return e in node_ids or expected.lower() in {labels.get(n, "") for n in node_ids}

    for c in pack.golden.checks:
        ok, detail = False, ""
        if c.kind == "pattern_includes":
            rows = store.findings(c.pattern)
            nodes = {view.c(n) for r in rows for n in r["payload"].get("nodes", [])}
            missing = [x for x in c.expect if not matches(x, nodes)]
            ok, detail = not missing, f"missing {missing}" if missing else f"found all {len(c.expect)}"
        elif c.kind == "search_finds":
            res = search(store, view, c.query or "", limit=25)
            ids = {r["id"] for r in res["documents"]} | {r["id"] for r in res["entities"]}
            missing = [x for x in c.expect if not matches(x, ids)]
            ok, detail = not missing, f"missing {missing}" if missing else "found"
        elif c.kind == "path_exists":
            rows = TEMPLATES["path_between"].run(view, {"a": c.a, "b": c.b, "max_hops": c.max_hops})
            ok = bool(rows)
            detail = rows[0]["title"] if rows else "no path"
        elif c.kind == "entity_exists":
            missing = [x for x in c.expect if view.c(x) not in view.nodes]
            ok, detail = not missing, f"missing {missing}" if missing else "present"
        elif c.kind == "count_at_least":
            kind, _, name = (c.what or "").partition(":")
            if kind == "edges":
                n = len(view.edges(name))
            elif kind == "entities":
                n = len(view.nodes_of(name))
            elif kind == "flags":
                n = len(view.flags(name))
            elif kind == "findings":
                n = len(store.findings(name))
            else:
                n = -1
            ok, detail = n >= c.at_least, f"{n} (need {c.at_least})"
        out.append({"name": c.name, "kind": c.kind, "passed": ok, "detail": detail})
    return out


def write_report(pack, store, view, results: dict, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or Path(os.environ.get("KG_STATE_DIR", "state")) / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{pack.name}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    c = store.counts()
    L = [f"# {pack.meta.title}", "", f"Pack `{pack.name}` v{pack.meta.version}, run {time.strftime('%Y-%m-%d %H:%M')}.", ""]
    if pack.meta.synthetic:
        L += ["This pack's data is synthetic: every name, address and account was made up by its generator.", ""]
    L += ["## Size", "", f"- Documents: {c['documents']}", f"- Entities: {c['entities']} "
          f"({results.get('resolve', {}).get('canonical_entities', '?')} after merging)", f"- Edges: {c['edges']}",
          f"- Flags: {c['flags']}", ""]
    L += ["| Entity type | Count |", "|---|---|"] + [f"| {k} | {v} |" for k, v in c["entities_by_type"].items()] + [""]
    L += ["| Relationship | Count |", "|---|---|"] + [f"| {k} | {v} |" for k, v in c["edges_by_type"].items()] + [""]
    L += ["Edges by lane: " + ", ".join(f"{k} {v}" for k, v in c["edges_by_lane"].items()), ""]
    ex = results.get("extract")
    if ex:
        L += ["## Text lane", ""]
        if "skipped" in ex:
            L += [f"Not run: {ex['skipped']}", ""]
        else:
            L += [f"- {k}: {v}" for k, v in ex.items()] + [""]
            rej = Counter(r[0] for r in store.db.execute("SELECT kind || ': ' || reason FROM rejected"))
            if rej:
                L += ["Facts rejected by the quote check:", ""] + [f"- {k}: {v}" for k, v in rej.most_common()] + [""]
    est = results.get("estimate")
    if est:
        L += ["## Cost", "", f"- Estimate for {est['documents']} documents on {est['model']} "
              f"({'batch' if est['batch'] else 'standard'}): ${est['cost_usd']:.2f} "
              f"(${est['cost_if_cache_misses_usd']:.2f} if the cache never hits)", ""]
    spend = store.spend_summary()
    if spend:
        L += ["| LLM service | Model | Kind | Requests | Input | Cache reads | Output | Cost |", "|---|---|---|---|---|---|---|---|"]
        for s in spend:
            L.append(f"| {s['provider']} | {s['model']} | {s['kind']} | {s['n']} | {s['input_tokens']} | "
                     f"{s['cache_read_tokens']} | {s['output_tokens']} | ${s['cost_usd']:.4f} |")
        L += ["", f"Total spent: ${store.total_spend():.4f} (cap ${pack.meta.cost.spend_cap_usd:.2f})", ""]
    elif pack.extract.enabled:
        L += ["No API money spent in this run.", ""]
    L += ["## Patterns", ""]
    for name, s in (results.get("patterns") or {}).items():
        L += [f"### {name}", "", s.get("description") or "", "", f"Status: {s['status']}, {s['rows']} results.", ""]
        for row in store.findings(name)[:5]:
            L.append(f"{row['rank']}. {row['title']}")
            q = row["payload"].get("quote")
            if q:
                L.append(f"   > {q[:200]}")
        L.append("")
    g = results.get("golden") or []
    if g:
        passed = sum(1 for x in g if x["passed"])
        L += ["## Checks against known answers", "", f"{passed} of {len(g)} passed.", "",
              "| Check | Result | Detail |", "|---|---|---|"]
        L += [f"| {x['name']} | {'pass' if x['passed'] else 'FAIL'} | {x['detail']} |" for x in g] + [""]
    merges = Counter(r[0] for r in store.db.execute("SELECT rule FROM merges"))
    if merges:
        L += ["## Merges", ""] + [f"- {k}: {v}" for k, v in merges.most_common()] + [""]
    path.write_text("\n".join(L))
    (out_dir / f"{pack.name}-latest.md").write_text("\n".join(L))
    (out_dir / f"{pack.name}-latest.json").write_text(json.dumps(results, indent=2, default=str))
    return path


def run_all(pack, provider: str = "offline", sample: bool = False, log=print, store: Store | None = None) -> dict:
    store = store or Store.for_pack(pack.name)
    results: dict = {}
    run_id = store.start_run("ingest")
    smp = pack.meta.sample.model_dump() if (sample and pack.meta.sample) else None
    log(f"ingest: pack {pack.name}" + (f", sample of {smp['size']}" if smp else ""))
    results["ingest"] = ingest(pack, store, run_id, sample=smp, log=log)
    store.finish_run(run_id, results["ingest"])
    results["extract"] = stage_extract(pack, store, provider, log=log)
    results["resolve"] = stage_resolve(pack, store, log=log)
    view, results["graph"] = stage_graph(pack, store, log=log)
    results["patterns"] = stage_patterns(pack, store, view, log=log)
    results["golden"] = check_golden(pack, store, view)
    results["report"] = str(write_report(pack, store, view, results))
    log(f"report: {results['report']}")
    return results


def pilot(pack, confirm_spend: bool = False, log=print, store: Store | None = None,
          full: bool = False, slice_docs: int = 20_000) -> dict:
    """The cost gate. Without confirm_spend it spends nothing and prints the estimate.

    ``full`` reads every document instead of the pack's sample. The paid part after the
    smoke batch goes in slices of ``slice_docs`` so each slice is saved before the next starts.
    """
    if not pack.extract.enabled:
        raise SystemExit(f"pack {pack.name} has no text lane; use `kg run`")
    store = store or Store.for_pack(pack.name)
    results: dict = {}
    run_id = store.start_run("ingest")
    smp = pack.meta.sample.model_dump() if (pack.meta.sample and not full) else None
    log(f"pilot: sampling {smp['size'] if smp else 'all'} documents")
    results["ingest"] = ingest(pack, store, run_id, sample=smp, log=log)
    store.finish_run(run_id, results["ingest"])
    docs = pending_docs(pack, store)
    reqs, _ = build_requests(pack, docs)
    est = estimate_text_cost(pack.extract.model, reqs, pack.meta.cost.est_output_tokens_per_doc, batch=True)
    results["estimate"] = est
    cap = pack.meta.cost.spend_cap_usd
    log(f"estimate: {est['documents']} documents in {est['requests']} requests on {est['model']} (batch): "
        f"about ${est['cost_usd']:.2f}, ${est['cost_if_cache_misses_usd']:.2f} if the cache never hits; cap ${cap:.2f}")
    if not confirm_spend:
        log("dry run: no API calls made. Re-run with --confirm-spend to pay for the text lane.")
        results["extract"] = {"skipped": "dry run (no --confirm-spend); structured lane only"}
    else:
        if est["cost_if_cache_misses_usd"] + store.total_spend() > cap:
            raise BudgetExceeded(f"estimate ${est['cost_if_cache_misses_usd']:.2f} would pass the ${cap:.2f} cap")
        smoke_n = min(pack.meta.cost.smoke_batch, len(docs))
        log(f"smoke batch: {smoke_n} documents first")
        before = store.total_spend()
        smoke = stage_extract(pack, store, "anthropic", log=log, docs=docs[:smoke_n])
        spent = store.total_spend() - before
        per_doc = spent / max(1, smoke.get("documents_ok", 0))
        limit = est["per_document_usd"] * pack.meta.cost.abort_if_over_estimate
        log(f"smoke batch cost ${spent:.4f} (${per_doc:.6f} per document, estimate ${est['per_document_usd']:.6f})")
        if per_doc > limit and est["per_document_usd"] > 0:
            results["extract"] = {"stopped": f"smoke batch cost ${per_doc:.6f}/doc, over {limit:.6f}", **smoke}
            log("stopping: the smoke batch cost more than expected. Nothing else was sent.")
        else:
            rest: Counter = Counter()
            while True:
                todo = pending_docs(pack, store, slice_docs)
                if not todo:
                    break
                part = stage_extract(pack, store, "anthropic", log=log, docs=todo)
                rest.update({k: v for k, v in part.items() if isinstance(v, int)})
                if not part.get("requests"):
                    break  # only documents with no text are left; they never get marked done
                log(f"  spent so far ${store.total_spend():.2f}")
            results["extract"] = {"smoke": smoke, "rest": dict(rest)}
    results["resolve"] = stage_resolve(pack, store, log=log)
    view, results["graph"] = stage_graph(pack, store, log=log)
    results["patterns"] = stage_patterns(pack, store, view, log=log)
    results["golden"] = check_golden(pack, store, view)
    results["report"] = str(write_report(pack, store, view, results))
    log(f"report: {results['report']}")
    return results
