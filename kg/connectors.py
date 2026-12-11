"""Connectors turn raw files into plain record dicts. They know file formats, never domains."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Iterator

from .transforms import parse_time


def iter_csv(path: Path, options: dict) -> Iterator[dict]:
    with path.open(newline="", encoding=options.get("encoding", "utf-8")) as f:
        for row in csv.DictReader(f, delimiter=options.get("delimiter", ",")):
            yield {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}


def iter_jsonl(path: Path, options: dict) -> Iterator[dict]:
    with path.open(encoding=options.get("encoding", "utf-8")) as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


_HEADER_FIELDS = {
    "message-id": "message_id", "date": "date", "from": "from", "to": "to", "cc": "cc", "bcc": "bcc",
    "subject": "subject", "x-from": "x_from", "x-to": "x_to", "x-cc": "x_cc", "x-bcc": "x_bcc",
    "x-folder": "x_folder", "x-origin": "x_origin", "in-reply-to": "in_reply_to",
}


def parse_mail_file(path: Path, root: Path) -> dict | None:
    try:
        with path.open("rb") as f:
            msg = BytesParser(policy=policy.compat32).parse(f)
    except Exception:
        return None
    rec = {}
    for header, key in _HEADER_FIELDS.items():
        v = msg.get(header)
        if v is not None:
            rec[key] = re.sub(r"\s+", " ", str(v)).strip()
    if msg.is_multipart():
        parts = []
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True) or b""
                parts.append(payload.decode(part.get_content_charset() or "latin-1", errors="replace"))
        body = "\n".join(parts)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            body = payload.decode(msg.get_content_charset() or "latin-1", errors="replace")
        else:
            body = str(msg.get_payload())
    rec["body"] = body.replace("\r\n", "\n")
    rel = path.relative_to(root)
    rec["path"] = str(rel)
    rec["mailbox"] = rel.parts[0] if len(rel.parts) > 1 else ""
    rec["folder"] = "/".join(rel.parts[1:-1])
    if "message_id" not in rec:
        rec["message_id"] = "path:" + str(rel)
    return rec


def mail_content_hash(rec: dict) -> str:
    """Same email in the sender's sent folder and each inbox: same sender, time, subject, body."""
    from_ = (rec.get("from") or "").lower()
    d = parse_time(rec.get("date"))
    stamp = d.isoformat() if d else (rec.get("date") or "")
    subject = re.sub(r"\s+", " ", rec.get("subject") or "").strip().lower()
    body = re.sub(r"\s+", " ", clean_email_body(rec.get("body") or "")).strip().lower()
    return hashlib.sha1(f"{from_}|{stamp}|{subject}|{body}".encode()).hexdigest()


_QUOTE_MARKERS = [
    re.compile(r"^-+\s*Original Message\s*-+", re.I | re.M),
    re.compile(r"^-+\s*Forwarded by ", re.I | re.M),
    re.compile(r"^\s*From:\s.+\n\s*(Sent|To):", re.I | re.M),
    re.compile(r"^.+ on \d{1,2}/\d{1,2}/\d{2,4} \d{1,2}:\d{2}(:\d{2})? (AM|PM)\s*$", re.M),
]


def clean_email_body(body: str) -> str:
    """Keep the new part of an email: cut quoted replies and forwarded chains."""
    cut = len(body)
    for pat in _QUOTE_MARKERS:
        m = pat.search(body)
        if m and m.start() < cut:
            cut = m.start()
    text = body[:cut]
    lines = [ln for ln in text.split("\n") if not ln.lstrip().startswith(">")]
    return "\n".join(lines).strip()


def _mail_files(root: Path) -> list[Path]:
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.startswith("."):
                continue
            out.append(Path(dirpath) / name)
    return sorted(out)


def iter_maildir(root: Path, options: dict, sample: dict | None = None) -> Iterator[dict]:
    """Walk a CMU-style maildir tree (mailbox/folder/.../N.). Dedupes by content.

    With ``sample`` it picks emails round-robin across mailboxes in a fixed,
    hash-based order (so reruns pick the same set), keeping years in
    ``prefer_years`` when given, until ``size`` unique emails are found.
    """
    files = _mail_files(root)
    seen: set[str] = set()
    if not sample:
        # sender's copy first, so the kept duplicate is the one from a sent folder
        files.sort(key=lambda p: (0 if "sent" in str(p.relative_to(root).parent).lower() else 1, str(p)))
        for p in files:
            rec = parse_mail_file(p, root)
            if not rec:
                continue
            h = mail_content_hash(rec)
            if h in seen:
                continue
            seen.add(h)
            rec["content_hash"] = h
            yield rec
        return
    groups: dict[str, list[Path]] = defaultdict(list)
    for p in files:
        rel = p.relative_to(root)
        groups[rel.parts[0] if len(rel.parts) > 1 else ""].append(p)
    for k in groups:
        groups[k].sort(key=lambda p: hashlib.sha1(str(p.relative_to(root)).encode()).hexdigest())
    size = int(sample.get("size", 10_000))
    years = set(sample.get("prefer_years") or [])
    cursors = {k: 0 for k in groups}
    order = sorted(groups)
    taken = 0
    while taken < size and order:
        still = []
        for k in order:
            if taken >= size:
                break
            lst, i = groups[k], cursors[k]
            while i < len(lst):
                rec = parse_mail_file(lst[i], root)
                i += 1
                if not rec:
                    continue
                if years:
                    d = parse_time(rec.get("date"))
                    if not d or d.year not in years:
                        continue
                h = mail_content_hash(rec)
                if h in seen:
                    continue
                seen.add(h)
                rec["content_hash"] = h
                taken += 1
                yield rec
                break
            cursors[k] = i
            if i < len(lst):
                still.append(k)
        order = still


def iter_source(src, pack, sample: dict | None = None) -> Iterator[dict]:
    path = pack.data_path(src.path)
    if not path.exists():
        raise FileNotFoundError(
            f"source {src.name}: {path} not found. Run `kg fetch --pack {pack.name}` or set KG_DATA_DIR."
        )
    if src.connector == "csv":
        it = iter_csv(path, src.options)
    elif src.connector == "jsonl":
        it = iter_jsonl(path, src.options)
    elif src.connector == "maildir":
        it = iter_maildir(path, src.options, sample)
    else:
        raise ValueError(f"unknown connector {src.connector}")
    limit = src.options.get("limit")
    for i, rec in enumerate(it):
        if limit and i >= int(limit):
            break
        yield rec
