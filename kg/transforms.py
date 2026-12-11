"""Value specs: a tiny pipe language packs use to pull values out of records.

A spec is a string like ``"to | each | lower"``: the first part names a field
(dotted paths allowed), each later part is a transform with an optional
argument in parentheses, e.g. ``"amount | float"`` or ``"name | split(' ') | first"``.
A spec that starts with ``=`` is a literal: ``"=active"``.
A spec in braces is a template over the record: ``"{first} {last}"``.

Transforms may return a list; ``each`` marks the value as a list so later
transforms apply element by element. Callers get a list of values back
(fan-out), with blanks dropped.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timezone
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any, Callable

_TRANSFORMS: dict[str, Callable[..., Any]] = {}


def transform(name: str):
    def wrap(fn):
        _TRANSFORMS[name] = fn
        return fn

    return wrap


def known_transforms() -> set[str]:
    return set(_TRANSFORMS)


class Many(list):
    """A list produced by fan-out; transforms after it apply per element."""


@transform("lower")
def _lower(v):
    return v.lower() if isinstance(v, str) else v


@transform("upper")
def _upper(v):
    return v.upper() if isinstance(v, str) else v


@transform("strip")
def _strip(v, chars=None):
    return v.strip(chars) if isinstance(v, str) else v


@transform("title")
def _title(v):
    return v.title() if isinstance(v, str) else v


@transform("int")
def _int(v):
    if v in (None, ""):
        return None
    return int(float(v))


@transform("float")
def _float(v):
    if v in (None, ""):
        return None
    return float(str(v).replace(",", "").replace("$", ""))


@transform("bool")
def _bool(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "y", "t"}


@transform("date")
def _date(v):
    d = parse_time(v)
    return d.date().isoformat() if d else None


@transform("datetime")
def _datetime(v):
    d = parse_time(v)
    return d.isoformat() if d else None


@transform("each")
def _each(v, sep=None):
    if v is None:
        return Many()
    if isinstance(v, (list, tuple)):
        return Many(v)
    if sep is not None:
        return Many(p for p in str(v).split(sep))
    return Many([v])


@transform("split")
def _split(v, sep=","):
    if v is None:
        return Many()
    return Many(p.strip() for p in str(v).split(sep) if p.strip())


@transform("first")
def _first(v):
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


@transform("last")
def _last(v):
    if isinstance(v, (list, tuple)):
        return v[-1] if v else None
    return v


@transform("email")
def _email(v):
    """Pull the bare address out of 'Name <a@b>' and lowercase it."""
    if not v:
        return None
    pairs = getaddresses([str(v)])
    for _, addr in pairs:
        addr = addr.strip().strip("'\"<>").lower()
        if "@" in addr:
            return addr
    s = str(v).strip().strip("'\"<>").lower()
    return s if "@" in s else None


@transform("emails")
def _emails(v):
    """All addresses in a header value, as a fan-out list."""
    if not v:
        return Many()
    if isinstance(v, (list, tuple)):
        v = ", ".join(str(x) for x in v)
    out = []
    for _, addr in getaddresses([str(v)]):
        addr = addr.strip().strip("'\"<>").lower()
        if "@" in addr and addr not in out:
            out.append(addr)
    return Many(out)


@transform("normalize_space")
def _normalize_space(v):
    return re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else v


@transform("normalize_address")
def _normalize_address(v):
    if not isinstance(v, str):
        return v
    s = v.lower()
    s = re.sub(r"[.,#]", " ", s)
    repl = {
        r"\bstreet\b": "st",
        r"\bavenue\b": "ave",
        r"\broad\b": "rd",
        r"\bsuite\b": "ste",
        r"\bapartment\b": "apt",
        r"\bboulevard\b": "blvd",
        r"\bdrive\b": "dr",
    }
    for pat, rep in repl.items():
        s = re.sub(pat, rep, s)
    return re.sub(r"\s+", " ", s).strip()


@transform("digits")
def _digits(v):
    return re.sub(r"\D", "", str(v)) if v not in (None, "") else None


@transform("hash")
def _hash(v):
    if v in (None, ""):
        return None
    return hashlib.sha1(str(v).encode()).hexdigest()[:16]


@transform("regex")
def _regex(v, pattern, group="1"):
    if not isinstance(v, str):
        return None
    m = re.search(pattern, v)
    if not m:
        return None
    g = int(group) if str(group).isdigit() else group
    return m.group(g)


@transform("default")
def _default(v, value=""):
    return value if v in (None, "") else v


@transform("prefix")
def _prefix(v, p=""):
    return f"{p}{v}" if v not in (None, "") else v


@transform("month")
def _month(v):
    d = parse_time(v)
    return d.strftime("%Y-%m") if d else None


def parse_time(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day, tzinfo=timezone.utc)
    s = str(v).strip()
    for fn in (_iso, _rfc2822):
        try:
            d = fn(s)
            if d:
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, IndexError):
            continue
    for fmt in ("%m/%d/%Y", "%m/%d/%Y %H:%M", "%d %b %Y", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _rfc2822(s):
    s = re.sub(r"\s*\([A-Z]{2,5}\)\s*$", "", s)
    return parsedate_to_datetime(s)


_STEP = re.compile(r"^\s*([a-z_]+)\s*(?:\((.*)\))?\s*$")


def _parse_args(raw: str | None) -> list[str]:
    if raw is None or raw.strip() == "":
        return []
    args, cur, quote = [], "", None
    for ch in raw:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur += ch
        elif ch in "'\"":
            quote = ch
        elif ch == ",":
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    args.append(cur if cur.strip() == "" and cur else cur.strip())
    return args


def _split_pipes(spec: str) -> list[str]:
    parts, cur, depth, quote = [], "", 0, None
    for ch in spec:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    parts.append(cur)
    return [p.strip() for p in parts]


def check_spec(spec: str) -> list[str]:
    """Return problems with a spec (unknown transforms, bad syntax)."""
    problems = []
    if not isinstance(spec, str) or not spec.strip():
        return ["empty value spec"]
    if spec.startswith("="):
        return []
    parts = _split_pipes(spec)
    for inner in re.findall(r"\{([^{}]+)\}", parts[0]):
        problems.extend(check_spec(inner))
    for step in parts[1:]:
        m = _STEP.match(step)
        if not m:
            problems.append(f"bad transform step {step!r} in {spec!r}")
        elif m.group(1) not in _TRANSFORMS:
            problems.append(f"unknown transform {m.group(1)!r} in {spec!r}")
    return problems


def get_field(record: dict, path: str):
    cur: Any = record
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _template(spec: str, record: dict) -> str | None:
    missing = False

    def sub(m):
        nonlocal missing
        inner = m.group(1)
        vals = evaluate(inner, record)
        if not vals:
            missing = True
            return ""
        return str(vals[0])

    out = re.sub(r"\{([^{}]+)\}", sub, spec)
    return None if missing else out


def evaluate(spec: Any, record: dict) -> list:
    """Evaluate a value spec against a record; always returns a list."""
    if spec is None:
        return []
    if not isinstance(spec, str):
        return [spec]
    if spec.startswith("="):
        return [spec[1:]]
    parts = _split_pipes(spec)
    head = parts[0]
    if "{" in head:
        value: Any = _template(head, record)
    else:
        value = get_field(record, head)
    for step in parts[1:]:
        m = _STEP.match(step)
        if not m:
            raise ValueError(f"bad transform step {step!r}")
        name, args = m.group(1), _parse_args(m.group(2))
        fn = _TRANSFORMS[name]
        if isinstance(value, Many) and name not in ("first", "last"):
            out = Many()
            for item in value:
                r = fn(item, *args)
                if isinstance(r, Many):
                    out.extend(r)
                else:
                    out.append(r)
            value = out
        else:
            value = fn(value, *args)
    if isinstance(value, (Many, list, tuple)):
        return [v for v in value if v not in (None, "")]
    return [] if value in (None, "") else [value]


def evaluate_one(spec: Any, record: dict):
    vals = evaluate(spec, record)
    return vals[0] if vals else None
