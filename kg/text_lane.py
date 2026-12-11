"""Text lane: the model reads only free text and returns facts with verbatim quotes.

Every fact is checked against the document before it is stored: the quote must
appear in the text (whitespace-insensitive) and an entity's name must appear in
the text. Anything that fails goes to ``rejected`` with the reason.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

from .connectors import clean_email_body
from .providers import LLMRequest, SpendGuard
from .structured import entity_id

LANE = "text"


# ---------------------------------------------------------------- prompt + schema
def output_schema(pack) -> dict:
    x = pack.extract
    ent_types = x.entities or ["_none"]
    rel_types = x.relationships or ["_none"]
    flags = x.flags or ["_none"]
    s = lambda **kw: {"type": "object", "additionalProperties": False, "required": list(kw), "properties": kw}  # noqa: E731
    string = {"type": "string"}
    return s(documents={"type": "array", "items": s(
        doc_id=string,
        entities={"type": "array", "items": s(
            ref=string, type={"type": "string", "enum": ent_types}, name=string, quote=string)},
        relationships={"type": "array", "items": s(
            type={"type": "string", "enum": rel_types}, **{"from": string}, to=string, detail=string, quote=string)},
        flags={"type": "array", "items": s(flag={"type": "string", "enum": flags}, quote=string)},
    )})


def system_prompt(pack) -> str:
    x, sch = pack.extract, pack.schema_
    lines = [x.instructions.strip(), "", "## What to extract", "", "Entity types:"]
    for t in x.entities:
        lines.append(f"- {t}: {sch.entities[t].description}")
    lines += ["", "Relationship types (from -> to):"]
    for r in x.relationships:
        rt = sch.relationships[r]
        detail = f" Put the {rt.detail_as} in detail." if rt.detail_as else " Leave detail empty."
        lines.append(f"- {r} ({'/'.join(rt.from_types())} -> {'/'.join(rt.to_types())}): {rt.description}{detail}")
    lines += ["", "Flags (only when the text clearly shows it):"]
    for f in x.flags:
        lines.append(f"- {f}: {sch.flags[f].description}")
    lines += [
        "",
        "## Rules",
        "- Read only the text of each document. The context fields are there to help you name people, not to extract from.",
        "- Every entity, relationship and flag needs a quote copied exactly from the text, a few words to one sentence long.",
        "- An entity's name must be written the way the text writes it.",
        "- Relationships refer to entities by their ref (e1, e2, ...) from the same document.",
        "- If a document has nothing to extract, return empty lists for it. Return one entry per document, in order.",
        "- Do not guess. Leave out anything the text does not say.",
    ]
    if pack.examples:
        lines += ["", "## Examples"]
        for ex in pack.examples:
            lines.append("Input:")
            lines.append(json.dumps([{"doc_id": ex.doc_id, "context": ex.context, "text": ex.text}], ensure_ascii=False))
            lines.append("Output:")
            lines.append(json.dumps({"documents": [{"doc_id": ex.doc_id, **_norm_example(ex.output)}]}, ensure_ascii=False))
    return "\n".join(lines).strip() + "\n"


def _norm_example(out: dict) -> dict:
    return {
        "entities": [{k: e.get(k, "") for k in ("ref", "type", "name", "quote")} for e in out.get("entities", [])],
        "relationships": [{k: r.get(k, "") for k in ("type", "from", "to", "detail", "quote")}
                          for r in out.get("relationships", [])],
        "flags": [{k: f.get(k, "") for k in ("flag", "quote")} for f in out.get("flags", [])],
    }


def document_input(pack, doc: dict) -> dict:
    x = pack.extract
    field = x.input.field
    text = doc.get("text") if field == "text" else _first(doc["fields"].get(field))
    text = text or ""
    if x.input.clean == "email_body":
        text = clean_email_body(text)
    text = text[: x.input.max_chars]
    ctx = {k: _first(doc["fields"].get(k)) if k not in ("title", "time") else doc.get(k)
           for k in x.context_fields}
    return {"doc_id": doc["doc_id"], "context": {k: v for k, v in ctx.items() if v}, "text": text}


def _first(v):
    if isinstance(v, list):
        return ", ".join(str(i) for i in v) if len(v) > 1 else (v[0] if v else None)
    return v


def build_requests(pack, docs: list[dict], per_request: int | None = None) -> tuple[list[LLMRequest], dict]:
    x = pack.extract
    n = per_request or x.documents_per_request
    sysp, schema = system_prompt(pack), output_schema(pack)
    inputs = {d["doc_id"]: document_input(pack, d) for d in docs}
    reqs = []
    ids = [d["doc_id"] for d in docs if inputs[d["doc_id"]]["text"].strip()]
    for i in range(0, len(ids), n):
        chunk = ids[i : i + n]
        user = json.dumps([inputs[d] for d in chunk], ensure_ascii=False)
        h = hashlib.sha1(f"{x.model}|{x.prompt_version}|{sysp}|{user}".encode()).hexdigest()[:20]
        reqs.append(LLMRequest(custom_id=f"r{i // n:06d}-{h}", system=sysp, user=user, schema=schema,
                               doc_ids=chunk, max_tokens=x.max_tokens))
    return reqs, inputs


# ---------------------------------------------------------------- verification
def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def locate(quote: str, text: str) -> tuple[int, int] | None:
    q = _ws(quote)
    if not q:
        return None
    pattern = r"\s+".join(re.escape(tok) for tok in q.split(" "))
    m = re.search(pattern, text)
    if not m:
        m = re.search(pattern, text, re.IGNORECASE)
    return (m.start(), m.end()) if m else None


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9@.&' -]", "", _ws(name).lower()).strip()


def apply_result(pack, store, doc_out: dict, inp: dict, run_id: str, stats: Counter):
    """Verify one document's extraction and write what passes.

    Quotes are checked against the text the model saw (cleaned and cut). Offsets
    are stored against the document's full text so the screen can highlight them.
    """
    doc_id = inp["doc_id"]
    text = inp["text"]
    doc = store.document(doc_id)
    when = doc.get("time") if doc else None
    raw = _raw_text(pack, doc) if doc else text

    def span(quote):
        if not locate(quote, text):
            return None
        hit = locate(quote, raw)
        start, end = hit if hit else (None, None)
        q = raw[start:end] if hit else _ws(quote)
        return start, end, q

    allowed_e = set(pack.extract.entities)
    allowed_r = set(pack.extract.relationships)
    allowed_f = set(pack.extract.flags)
    refs: dict[str, str] = {}
    for e in doc_out.get("entities", []):
        name, typ = _ws(e.get("name", "")), e.get("type")
        if typ not in allowed_e:
            store.reject(doc_id, "entity", "type not allowed", e, run_id)
            stats["rejected"] += 1
            continue
        if not name or not locate(name, text):
            store.reject(doc_id, "entity", "name not in text", e, run_id)
            stats["rejected"] += 1
            continue
        sp = span(e.get("quote", ""))
        if not sp:
            store.reject(doc_id, "entity", "quote not in text", e, run_id)
            stats["rejected"] += 1
            continue
        key = name_key(name)
        eid = entity_id(typ, key)
        disp = pack.schema_.entities[typ].display
        props = {disp: name} if disp else {}
        store.upsert_entity(eid, typ, key, name, props, LANE, doc_id=doc_id, field="text",
                            quote=sp[2], start=sp[0], end=sp[1], run_id=run_id)
        refs[e.get("ref")] = eid
        stats["entities"] += 1
    for r in doc_out.get("relationships", []):
        typ = r.get("type")
        if typ not in allowed_r:
            store.reject(doc_id, "relationship", "type not allowed", r, run_id)
            stats["rejected"] += 1
            continue
        src, dst = refs.get(r.get("from")), refs.get(r.get("to"))
        if not src or not dst:
            store.reject(doc_id, "relationship", "ref to a rejected or missing entity", r, run_id)
            stats["rejected"] += 1
            continue
        rt = pack.schema_.relationships[typ]
        if src.split(":", 1)[0] not in rt.from_types() or dst.split(":", 1)[0] not in rt.to_types():
            store.reject(doc_id, "relationship", "entity types don't fit the relationship", r, run_id)
            stats["rejected"] += 1
            continue
        sp = span(r.get("quote", ""))
        if not sp:
            store.reject(doc_id, "relationship", "quote not in text", r, run_id)
            stats["rejected"] += 1
            continue
        props = {}
        if rt.detail_as and _ws(r.get("detail", "")):
            props[rt.detail_as] = _ws(r["detail"])
        store.add_edge(typ, src, dst, LANE, props=props, valid_from=when if rt.temporal else None,
                       valid_to=None, doc_id=doc_id, field="text", quote=sp[2], start=sp[0], end=sp[1],
                       run_id=run_id)
        stats["relationships"] += 1
    for f in doc_out.get("flags", []):
        if f.get("flag") not in allowed_f:
            store.reject(doc_id, "flag", "flag not allowed", f, run_id)
            stats["rejected"] += 1
            continue
        sp = span(f.get("quote", ""))
        if not sp:
            store.reject(doc_id, "flag", "quote not in text", f, run_id)
            stats["rejected"] += 1
            continue
        store.add_flag(doc_id, f["flag"], sp[2], sp[0], sp[1], run_id)
        stats["flags"] += 1


def _raw_text(pack, doc: dict) -> str:
    field = pack.extract.input.field
    return (doc.get("text") if field == "text" else _first(doc["fields"].get(field))) or ""


def _mark(store, doc_id, status, run_id, version):
    store.db.execute("INSERT OR REPLACE INTO extracted VALUES (?,?,?,?)", (doc_id, status, run_id, version))


def pending_docs(pack, store, limit: int | None = None) -> list[dict]:
    src = pack.extract.input.source
    done = {r[0] for r in store.db.execute(
        "SELECT doc_id FROM extracted WHERE prompt_version=?", (pack.extract.prompt_version,))}
    docs = [d for d in store.documents(source=src) if d["doc_id"] not in done]
    return docs[:limit] if limit else docs


def run_text_lane(pack, store, provider, run_id: str, docs: list[dict], guard: SpendGuard | None, log=print) -> dict:
    """Send docs to the provider, verify, store. Cached answers are reused for free."""
    stats: Counter = Counter()
    if not docs:
        return dict(stats)
    reqs, inputs = build_requests(pack, docs)
    version = pack.extract.prompt_version
    todo, cached = [], {}
    for r in reqs:
        hit = store.cache_get(f"{provider.name}|{r.custom_id}")
        if hit:
            cached[r.custom_id] = hit[0]
        else:
            todo.append(r)
    stats["requests"] = len(reqs)
    stats["cached_requests"] = len(cached)
    kwargs = {"out_tokens_per_doc": pack.meta.cost.est_output_tokens_per_doc} if provider.paid else {}
    results = provider.run(todo, guard, log=log, **kwargs) if todo else []
    by_id = {r.custom_id: r for r in reqs}
    retry_docs: list[str] = []
    answers: dict[str, dict] = dict(cached)
    for res in results:
        if res.status == "ok":
            answers[res.custom_id] = res.data
            store.cache_put(f"{provider.name}|{res.custom_id}", res.data, res.usage)
        else:
            stats[f"request_{res.status}"] += 1
            retry_docs.extend(by_id[res.custom_id].doc_ids)
    for cid, data in answers.items():
        req = by_id[cid]
        got = {d.get("doc_id"): d for d in (data or {}).get("documents", [])}
        for doc_id in req.doc_ids:
            out = got.get(doc_id)
            if out is None:
                retry_docs.append(doc_id)
                continue
            apply_result(pack, store, out, inputs[doc_id], run_id, stats)
            _mark(store, doc_id, "ok", run_id, version)
            stats["documents_ok"] += 1
    store.db.commit()
    if retry_docs:
        # one document per request, once; a second failure is recorded and left alone
        single, _ = build_requests(pack, [inputs_doc for inputs_doc in docs if inputs_doc["doc_id"] in set(retry_docs)], 1)
        log(f"  retrying {len(single)} documents one at a time")
        again = provider.run(single, guard, log=log, **kwargs) if single else []
        sid = {r.custom_id: r for r in single}
        for res in again:
            doc_id = sid[res.custom_id].doc_ids[0]
            outs = (res.data or {}).get("documents", []) if res.status == "ok" else []
            if res.status == "ok" and outs:
                store.cache_put(f"{provider.name}|{res.custom_id}", res.data, res.usage)
                apply_result(pack, store, outs[0], inputs[doc_id], run_id, stats)
                _mark(store, doc_id, "ok", run_id, version)
                stats["documents_ok"] += 1
            else:
                _mark(store, doc_id, res.status if res.status != "ok" else "empty", run_id, version)
                stats[f"documents_{res.status}"] += 1
        store.db.commit()
    return dict(stats)
