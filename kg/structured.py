"""Structured lane: map record fields to documents, entities and edges. Deterministic and free."""

from __future__ import annotations

import itertools
from collections import Counter

from .connectors import iter_source
from .transforms import evaluate, evaluate_one, parse_time

LANE = "structured"


def entity_id(type_: str, key) -> str:
    return f"{type_}:{key}"


def coerce(value, type_: str):
    if value in (None, ""):
        return None
    try:
        if type_ == "int":
            return int(float(value))
        if type_ == "float":
            return float(value)
        if type_ == "bool":
            return value if isinstance(value, bool) else str(value).lower() in {"1", "true", "yes", "y"}
        if type_ == "date":
            d = parse_time(value)
            return d.date().isoformat() if d else None
        if type_ == "datetime":
            d = parse_time(value)
            return d.isoformat() if d else None
        if type_ == "list":
            return value if isinstance(value, list) else [value]
    except (TypeError, ValueError):
        return None
    return str(value)


def _props(spec_props: dict, record: dict, declared: dict[str, str]) -> dict:
    out = {}
    for k, spec in spec_props.items():
        vals = evaluate(spec, record)
        t = declared.get(k, "string")
        if t == "list":
            out[k] = vals
        else:
            out[k] = coerce(vals[0], t) if vals else None
    return out


def _when(spec, record) -> bool:
    if not spec:
        return True
    v = evaluate_one(spec, record)
    return bool(v) and str(v).lower() not in {"0", "false", "no"}


def ingest(pack, store, run_id: str, sample: dict | None = None, log=print) -> dict:
    schema = pack.schema_
    stats = Counter()
    sample_source = pack.meta.sample.source if (sample and pack.meta.sample) else None
    store.clear_all_facts()
    for src in pack.meta.sources:
        mapping = pack.structured.sources[src.name]
        doc_type = mapping.document.type if mapping.document else None
        n_src = 0
        for record in iter_source(src, pack, sample if src.name == sample_source else None):
            n_src += 1
            doc_id = None
            rid = evaluate_one(mapping.record_id, record) if mapping.record_id else None
            ref = f"{src.name}#{rid}" if rid is not None else f"{src.name}#{n_src}"
            if mapping.document:
                d = mapping.document
                raw_id = evaluate_one(d.id, record)
                if raw_id is None:
                    stats["records_without_id"] += 1
                    continue
                doc_id = entity_id(doc_type, raw_id)
                time_ = evaluate_one(d.time, record) if d.time else None
                t = parse_time(time_)
                store.upsert_document({
                    "doc_id": doc_id,
                    "type": doc_type,
                    "source": src.name,
                    "title": evaluate_one(d.title, record) if d.title else None,
                    "text": evaluate_one(d.text, record) if d.text else None,
                    "time": t.isoformat() if t else None,
                    "fields": {k: evaluate(v, record) for k, v in d.fields.items()},
                    "content_hash": record.get("content_hash"),
                })
                stats["documents"] += 1
            for e in mapping.entities:
                if not _when(e.when, record):
                    continue
                et = schema.entities[e.type]
                props = _props(e.props, record, et.properties)
                for key in evaluate(e.key, record):
                    eid = entity_id(e.type, key)
                    name = props.get(et.display) if et.display else None
                    store.upsert_entity(eid, e.type, str(key), str(name) if name else str(key), props, LANE,
                                        doc_id=doc_id, field=f"{ref}:{e.key}", run_id=run_id)
                    stats[f"entity:{e.type}"] += 1
            for ed in mapping.edges:
                if not _when(ed.when, record):
                    continue
                rt = schema.relationships[ed.type]
                srcs = [doc_id] if ed.from_ == "document" else [
                    entity_id(ed.from_.type, k) for k in evaluate(ed.from_.key, record)]
                dsts = [doc_id] if ed.to == "document" else [
                    entity_id(ed.to.type, k) for k in evaluate(ed.to.key, record)]
                props = _props(ed.props, record, rt.properties)
                vf = vt = None
                if ed.time:
                    t = parse_time(evaluate_one(ed.time, record))
                    vf = vt = t.isoformat() if t else None
                if ed.valid_from:
                    t = parse_time(evaluate_one(ed.valid_from, record))
                    vf = t.isoformat() if t else vf
                if ed.valid_to:
                    t = parse_time(evaluate_one(ed.valid_to, record))
                    vt = t.isoformat() if t else vt
                for s, d in itertools.product(srcs, dsts):
                    if s is None or d is None or s == d:
                        continue
                    for endpoint, spec in ((s, ed.from_), (d, ed.to)):
                        if spec != "document" and store.entity(endpoint) is None:
                            t, k = endpoint.split(":", 1)
                            store.upsert_entity(endpoint, t, k, k, {}, LANE, doc_id=doc_id,
                                                field=f"{ref}:{spec.key}", run_id=run_id)
                    store.add_edge(ed.type, s, d, LANE, props=props, valid_from=vf, valid_to=vt, doc_id=doc_id,
                                   field=ref, run_id=run_id)
                    stats[f"edge:{ed.type}"] += 1
            if n_src % 2000 == 0:
                store.db.commit()
        store.db.commit()
        log(f"  {src.name}: {n_src} records")
    return dict(stats)
