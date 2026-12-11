"""Export the Enron graph in the shape kg-dea's Neo4j loader reads.

    uv run python packs/enron/export_kg_dea.py --out results/enron-full/kg-dea-export

kg-dea's loader (inteldoc/neo.py, load()) takes Python structures, not a file:
  entities: {id, name, kind, place, aliases} and a domain map (entity -> organization)
  rows:     {rid, subject, predicate, object, cable, paragraph, date, until_date,
             classification, controls, agency}
and writes (:Entity:<Kind>) nodes plus one relationship per row, typed by the
predicate in upper case.

This writes the same two record shapes as JSON Lines, with extra keys the loader
does not read yet: dataset, quote, start, end, lane, count. Every id is prefixed
with the dataset name so it cannot collide with another dataset's ids in one
database.

  entities.jsonl.xz   one node per line
  evidence.jsonl.xz   one relationship per line; `cable` is the email id
  flags.jsonl.xz      flagged passages (email id, flag, quote)
  emails.jsonl.xz     one line per email: id, date, subject, sender, recipients, mailbox,
                      and its file path in the maildir when the maildir is on disk
  manifest.json       counts and the key list
"""

from __future__ import annotations

import json
import lzma
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

NODE_TYPES = ("Person", "Organization", "Deal", "Location")


def _day(t):
    return (t or "")[:10]


_MSG_ID = re.compile(rb"^Message-ID:\s*<([^>]+)>", re.I | re.M)


def _paths_by_message_id(root: Path) -> dict[str, str]:
    """Message-ID -> file path inside the maildir, read from each file's first header lines."""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in sorted(files):
            p = Path(dirpath) / name
            with open(p, "rb") as fh:
                m = _MSG_ID.search(fh.read(600))
            if m:
                out.setdefault(m.group(1).decode("latin-1"), str(p.relative_to(root)))
    return out


def export(store, out_dir: Path | str, dataset: str, log=print, maildir: Path | str | None = None) -> dict:
    db = store.db
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pre = dataset + ":"

    canon = {r[0]: r[1] or r[0] for r in db.execute("SELECT entity_id, canonical_id FROM entities")}
    ents = {r[0]: {"type": r[1], "name": r[2] or r[0]} for r in db.execute(
        f"SELECT entity_id, type, name FROM entities WHERE entity_id = canonical_id "
        f"AND type IN ({','.join('?' * len(NODE_TYPES))})", NODE_TYPES)}

    # Aliases: other names merged into the entity, and a person's email addresses.
    aliases = defaultdict(list)
    for eid, name in db.execute("SELECT entity_id, name FROM entities WHERE entity_id != canonical_id"):
        c = canon[eid]
        if c in ents and name and name != ents[c]["name"] and name not in aliases[c]:
            aliases[c].append(name)
    for src, dst in db.execute("SELECT src, dst FROM edges WHERE type = 'USES'"):
        c = canon.get(src, src)
        addr = dst.split(":", 1)[1]
        if c in ents and addr not in aliases[c]:
            aliases[c].append(addr)

    mailbox = {}
    def agency(doc_id):
        if doc_id not in mailbox:
            row = db.execute("SELECT fields FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            mailbox[doc_id] = ((json.loads(row[0] or "{}").get("mailbox") or [""])[0]) if row else ""
        return mailbox[doc_id]

    # Relationships. Text facts carry the quote and the email they came from.
    # EMAILED is a per-pair total from the headers, so it has a count and no single email.
    counts, used, works = Counter(), set(), defaultdict(Counter)
    with lzma.open(out / "evidence.jsonl.xz", "wt", encoding="utf-8", preset=6) as f:
        cur = db.execute("SELECT edge_id, type, src, dst, props, valid_from, valid_to, doc_id, lane, quote, start, end "
                         "FROM edges WHERE lane = 'text' OR type = 'EMAILED' ORDER BY edge_id")
        for rid, typ, src, dst, props, vf, vt, doc_id, lane, quote, start, end in cur:
            s, o = canon.get(src, src), canon.get(dst, dst)
            if s not in ents or o not in ents:
                counts["skipped: endpoint is not an exported node"] += 1
                continue
            p = json.loads(props or "{}")
            row = {"rid": rid, "subject": pre + s, "predicate": typ.lower(), "object": pre + o,
                   "cable": doc_id.split(":", 1)[1] if doc_id else "", "paragraph": 0,
                   "date": _day(vf), "until_date": _day(vt) if lane != "text" else "",
                   "classification": "U", "controls": "", "agency": agency(doc_id) if doc_id else "",
                   "dataset": dataset, "lane": lane, "quote": quote or "", "start": start, "end": end}
            if typ == "EMAILED":
                row["count"] = p.get("count", 1)
            elif p.get("title"):
                row["title"] = p["title"]
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[typ.lower()] += 1
            used.update((s, o))
            if typ == "WORKS_FOR":
                works[s][o] += 1

    # Domain, as kg-dea uses it: an organization is its own; a person belongs to the
    # organization most often named as their employer.
    n_nodes = Counter()
    with lzma.open(out / "entities.jsonl.xz", "wt", encoding="utf-8", preset=6) as f:
        for eid, e in ents.items():
            kind = e["type"].lower()
            dom = eid if kind == "organization" else (works[eid].most_common(1)[0][0] if works.get(eid) else "")
            f.write(json.dumps({"id": pre + eid, "name": e["name"], "kind": kind, "place": "",
                                "aliases": aliases.get(eid, []), "domain": pre + dom if dom else "",
                                "domain_name": ents[dom]["name"] if dom else "", "dataset": dataset,
                                "connected": eid in used}, ensure_ascii=False) + "\n")
            n_nodes[kind] += 1

    n_flags = Counter()
    with lzma.open(out / "flags.jsonl.xz", "wt", encoding="utf-8", preset=6) as f:
        for doc_id, flag, quote, start, end in db.execute("SELECT doc_id, flag, quote, start, end FROM flags"):
            f.write(json.dumps({"cable": doc_id.split(":", 1)[1], "flag": flag, "quote": quote, "start": start,
                                "end": end, "dataset": dataset}, ensure_ascii=False) + "\n")
            n_flags[flag] += 1

    paths = _paths_by_message_id(Path(maildir)) if maildir and Path(maildir).is_dir() else {}
    n_emails = n_paths = 0
    with lzma.open(out / "emails.jsonl.xz", "wt", encoding="utf-8", preset=6) as f:
        for doc_id, title, time, fields in db.execute("SELECT doc_id, title, time, fields FROM documents ORDER BY doc_id"):
            fl, mid = json.loads(fields or "{}"), doc_id.split(":", 1)[1]
            row = {"cable": mid, "date": time or "", "subject": title or "", "from": fl.get("from") or [],
                   "to": fl.get("to") or [], "cc": fl.get("cc") or [], "agency": (fl.get("mailbox") or [""])[0],
                   "folder": (fl.get("folder") or [""])[0], "path": paths.get(mid, ""), "dataset": dataset}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            n_emails += 1
            n_paths += bool(row["path"])

    manifest = {
        "dataset": dataset, "id_prefix": pre,
        "reads_like": "kg-dea inteldoc/neo.py load(): entities and evidence rows",
        "nodes": dict(n_nodes), "nodes_with_a_relationship": len(used),
        "relationships": {k: v for k, v in counts.items() if not k.startswith("skipped")},
        "skipped": {k: v for k, v in counts.items() if k.startswith("skipped")},
        "flags": dict(n_flags), "emails": n_emails, "emails_with_a_maildir_path": n_paths,
        "extra_keys_the_loader_does_not_read_yet": {
            "entities": ["dataset", "connected"],
            "evidence": ["dataset", "lane", "quote", "start", "end", "count", "title"]},
        "notes": ["cable is the email's Message-ID; the raw email is the document with that id",
                  "paragraph is always 0; start and end are character offsets of the quote in the email body after quoted "
                  "replies and forwards are cut, so find the quote in the raw email by its text",
                  "emailed rows are per-pair totals from headers: count, first date in date, last in until_date, no cable",
                  "agency is the mailbox the email was found in", "classification is U and controls empty throughout"],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    log(f"  wrote {sum(n_nodes.values())} nodes, {sum(manifest['relationships'].values())} relationships, "
        f"{sum(n_flags.values())} flags to {out}")
    return manifest


if __name__ == "__main__":
    import argparse

    from kg.pack import load_pack
    from kg.store import Store

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="directory to write the export into")
    ap.add_argument("--pack", default="enron")
    a = ap.parse_args()
    pk = load_pack(a.pack)
    src = next((s for s in pk.meta.sources if s.connector == "maildir"), None)
    export(Store.for_pack(a.pack), a.out, dataset=a.pack, maildir=pk.data_path(src.path) if src else None)
