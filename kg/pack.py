"""Domain packs: load the YAML files of a pack and check them.

The engine never names a use case. Everything domain-specific (entity types,
relationship types, flags, prompts, patterns) comes from a pack directory.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .transforms import check_spec

PROPERTY_TYPES = {"string", "int", "float", "bool", "date", "datetime", "list"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ---------- pack.yaml ----------
class SourceSpec(Strict):
    name: str
    connector: Literal["csv", "jsonl", "maildir"]
    path: str
    options: dict[str, Any] = Field(default_factory=dict)


class FetchSpec(Strict):
    url: str
    dest: str = "data"
    expect: str | None = None
    sha256: str | None = None
    unpack: bool = True
    approx_size: str | None = None


class SampleSpec(Strict):
    source: str
    size: int = 10_000
    stratify_by: str | None = None
    prefer_years: list[int] = Field(default_factory=list)


class CostSpec(Strict):
    spend_cap_usd: float = 5.0
    est_output_tokens_per_doc: int = 350
    smoke_batch: int = 1000
    abort_if_over_estimate: float = 1.5


class PackMeta(Strict):
    name: str
    title: str
    description: str = ""
    version: int = 1
    sources: list[SourceSpec]
    fetch: FetchSpec | None = None
    sample: SampleSpec | None = None
    cost: CostSpec = Field(default_factory=CostSpec)
    synthetic: bool = False


# ---------- schema.yaml ----------
class EntityType(Strict):
    description: str = ""
    properties: dict[str, str] = Field(default_factory=dict)
    display: str | None = None

    @field_validator("properties")
    @classmethod
    def _types(cls, v):
        for k, t in v.items():
            if t not in PROPERTY_TYPES:
                raise ValueError(f"property {k!r} has unknown type {t!r}")
        return v


class DerivedSpec(Strict):
    hops: list[str]
    aggregate: list[Literal["count", "first", "last", "by_month"]] = Field(
        default_factory=lambda: ["count", "first", "last"]
    )
    min_count: int = 1
    undirected: bool = False


class RelationshipType(Strict):
    description: str = ""
    from_: str | list[str] = Field(alias="from")
    to: str | list[str]
    temporal: bool = False
    properties: dict[str, str] = Field(default_factory=dict)
    detail_as: str | None = None
    derived: DerivedSpec | None = None

    def from_types(self) -> list[str]:
        return [self.from_] if isinstance(self.from_, str) else list(self.from_)

    def to_types(self) -> list[str]:
        return [self.to] if isinstance(self.to, str) else list(self.to)


class FlagType(Strict):
    description: str
    applies_to: str | None = None


class DocumentType(Strict):
    description: str = ""


class Schema(Strict):
    documents: dict[str, DocumentType] = Field(default_factory=dict)
    entities: dict[str, EntityType]
    relationships: dict[str, RelationshipType] = Field(default_factory=dict)
    flags: dict[str, FlagType] = Field(default_factory=dict)

    def node_types(self) -> set[str]:
        return set(self.entities) | set(self.documents)


# ---------- structured.yaml ----------
class EndpointSpec(Strict):
    type: str
    key: str


class DocSpec(Strict):
    type: str
    id: str
    title: str | None = None
    text: str | None = None
    time: str | None = None
    fields: dict[str, str] = Field(default_factory=dict)


class EntitySpec(Strict):
    type: str
    key: str
    props: dict[str, str] = Field(default_factory=dict)
    when: str | None = None


class EdgeSpec(Strict):
    type: str
    from_: EndpointSpec | Literal["document"] = Field(alias="from")
    to: EndpointSpec | Literal["document"]
    time: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    props: dict[str, str] = Field(default_factory=dict)
    when: str | None = None


class SourceMapping(Strict):
    record_id: str | None = None
    document: DocSpec | None = None
    entities: list[EntitySpec] = Field(default_factory=list)
    edges: list[EdgeSpec] = Field(default_factory=list)


class Structured(Strict):
    sources: dict[str, SourceMapping] = Field(default_factory=dict)


# ---------- extract.yaml ----------
class ExtractInput(Strict):
    source: str
    field: str = "text"
    clean: Literal["none", "email_body"] = "none"
    max_chars: int = 4000


class Extract(Strict):
    enabled: bool = False
    model: str = "claude-haiku-5-5"
    effort: Literal["low", "medium", "high"] = "low"
    documents_per_request: int = 20
    max_tokens: int = 8000
    input: ExtractInput | None = None
    entities: list[str] = Field(default_factory=list)
    relationships: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    context_fields: list[str] = Field(default_factory=list)
    instructions: str = ""
    prompt_version: str = "1"


class Example(Strict):
    doc_id: str
    text: str
    context: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any]


# ---------- resolve.yaml ----------
class DeriveEntity(Strict):
    from_type: str
    field: str = "key"
    regex: str
    create_type: str
    key: str
    props: dict[str, str] = Field(default_factory=dict)
    link: str


class SameIf(Strict):
    type: str
    shares_neighbor_via: str


class Fuzzy(Strict):
    type: str
    first_field: str = "first_name"
    last_field: str = "last_name"
    name_field: str = "name"
    block_on: str = "last_name"
    threshold: float = 0.93


class Resolve(Strict):
    derive_entities: list[DeriveEntity] = Field(default_factory=list)
    same_if: list[SameIf] = Field(default_factory=list)
    fuzzy: list[Fuzzy] = Field(default_factory=list)
    nicknames: str | None = None
    aliases: dict[str, str] = Field(default_factory=dict)
    overrides: str | None = None


# ---------- patterns / views / golden ----------
class PatternSpec(Strict):
    name: str
    description: str = ""
    template: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    cypher: str | None = None


class Views(Strict):
    title: str | None = None
    colors: dict[str, str] = Field(default_factory=dict)
    search_types: list[str] = Field(default_factory=list)
    entity_page_edges: int = 50


class GoldenCheck(Strict):
    name: str
    kind: Literal["pattern_includes", "search_finds", "path_exists", "entity_exists", "count_at_least"]
    pattern: str | None = None
    expect: list[str] = Field(default_factory=list)
    query: str | None = None
    a: str | None = None
    b: str | None = None
    max_hops: int = 4
    what: str | None = None
    at_least: int = 1


class Golden(Strict):
    checks: list[GoldenCheck] = Field(default_factory=list)


class Pack(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    root: Path
    meta: PackMeta
    schema_: Schema
    structured: Structured
    extract: Extract
    examples: list[Example]
    resolve: Resolve
    patterns: list[PatternSpec]
    views: Views
    golden: Golden

    @property
    def name(self) -> str:
        return self.meta.name

    def path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    def data_path(self, rel: str) -> Path:
        """Data paths resolve against KG_DATA_DIR when set (KG_DATA_DIR/<rel>, else
        KG_DATA_DIR/<pack>/<rel>), otherwise against the pack directory."""
        p = Path(rel)
        if p.is_absolute():
            return p
        base = os.environ.get("KG_DATA_DIR")
        if base:
            direct = Path(base) / p
            return direct if direct.exists() else Path(base) / self.name / p
        return self.root / p


class PackError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def _yaml(path: Path, default):
    if not path.exists():
        return default
    with path.open() as f:
        data = yaml.safe_load(f)
    return default if data is None else data


def find_pack(name_or_path: str) -> Path:
    p = Path(name_or_path)
    if p.is_dir() and (p / "pack.yaml").exists():
        return p
    for base in [Path(os.environ.get("KG_PACKS_DIR", "packs")), Path(__file__).resolve().parent.parent / "packs"]:
        cand = base / name_or_path
        if (cand / "pack.yaml").exists():
            return cand
    raise PackError([f"no pack named {name_or_path!r} (looked in ./packs and KG_PACKS_DIR)"])


def load_pack(name_or_path: str, check: bool = True) -> Pack:
    root = find_pack(name_or_path)
    problems: list[str] = []

    def model(cls, data, label):
        try:
            return cls.model_validate(data)
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"])
                problems.append(f"{label}: {loc}: {err['msg']}")
            return None

    meta = model(PackMeta, _yaml(root / "pack.yaml", {}), "pack.yaml")
    schema = model(Schema, _yaml(root / "schema.yaml", {}), "schema.yaml")
    structured = model(Structured, {"sources": _yaml(root / "structured.yaml", {})}, "structured.yaml")
    extract = model(Extract, _yaml(root / "extract.yaml", {}), "extract.yaml")
    resolve = model(Resolve, _yaml(root / "resolve.yaml", {}), "resolve.yaml")
    patterns_raw = _yaml(root / "patterns.yaml", [])
    patterns = [model(PatternSpec, p, f"patterns.yaml[{i}]") for i, p in enumerate(patterns_raw)]
    views = model(Views, _yaml(root / "views.yaml", {}), "views.yaml")
    golden = model(Golden, _yaml(root / "golden.yaml", {}), "golden.yaml")
    examples = []
    ex_dir = root / "examples"
    if ex_dir.is_dir():
        for f in sorted(ex_dir.glob("*.yaml")):
            ex = model(Example, _yaml(f, {}), f"examples/{f.name}")
            if ex:
                examples.append(ex)
    if problems:
        raise PackError(problems)
    pack = Pack(
        root=root,
        meta=meta,
        schema_=schema,
        structured=structured,
        extract=extract,
        examples=examples,
        resolve=resolve,
        patterns=[p for p in patterns if p],
        views=views,
        golden=golden,
    )
    if check:
        problems = validate_pack(pack)
        if problems:
            raise PackError(problems)
    return pack


def validate_pack(pack: Pack) -> list[str]:
    """Cross-file checks: every name a file uses must be declared in schema.yaml."""
    from .patterns import TEMPLATES

    p: list[str] = []
    s = pack.schema_
    nodes = s.node_types()
    rels = s.relationships
    if set(s.entities) & set(s.documents):
        p.append("schema.yaml: a type is both a document type and an entity type")
    for rname, r in rels.items():
        for t in r.from_types() + r.to_types():
            if t not in nodes:
                p.append(f"schema.yaml: relationship {rname} uses unknown type {t}")
        if r.derived:
            for hop in r.derived.hops:
                base = hop.strip("<>")
                for part in base.split("|"):
                    if part not in rels:
                        p.append(f"schema.yaml: derived {rname} hop {hop!r} names unknown relationship {part}")
                if not (hop.startswith("<") ^ hop.endswith(">")):
                    p.append(f"schema.yaml: derived {rname} hop {hop!r} must start with < or end with >")
    for fname, f in s.flags.items():
        if f.applies_to and f.applies_to not in nodes:
            p.append(f"schema.yaml: flag {fname} applies to unknown type {f.applies_to}")

    source_names = {src.name for src in pack.meta.sources}
    for src in pack.meta.sources:
        if src.name not in pack.structured.sources:
            p.append(f"structured.yaml: no mapping for source {src.name}")
    for sname, m in pack.structured.sources.items():
        where = f"structured.yaml: {sname}"
        if sname not in source_names:
            p.append(f"{where}: not a source in pack.yaml")
        if m.record_id:
            p.extend(f"{where}: {x}" for x in check_spec(m.record_id))
        if m.document:
            if m.document.type not in s.documents:
                p.append(f"{where}: document type {m.document.type} not in schema.yaml documents")
            for spec in [m.document.id, m.document.title, m.document.text, m.document.time, *m.document.fields.values()]:
                if spec:
                    p.extend(f"{where}: {x}" for x in check_spec(spec))
        for e in m.entities:
            if e.type not in s.entities:
                p.append(f"{where}: entity type {e.type} not in schema.yaml")
            for spec in [e.key, e.when, *e.props.values()]:
                if spec:
                    p.extend(f"{where}: {x}" for x in check_spec(spec))
            for prop in e.props:
                if e.type in s.entities and prop not in s.entities[e.type].properties:
                    p.append(f"{where}: {e.type}.{prop} not declared in schema.yaml")
        for ed in m.edges:
            if ed.type not in rels:
                p.append(f"{where}: relationship {ed.type} not in schema.yaml")
                continue
            r = rels[ed.type]
            if r.derived:
                p.append(f"{where}: {ed.type} is derived and can't be mapped directly")
            for side, allowed in (("from_", r.from_types()), ("to", r.to_types())):
                ep = getattr(ed, side)
                t = m.document.type if ep == "document" and m.document else (None if ep == "document" else ep.type)
                if ep == "document" and not m.document:
                    p.append(f"{where}: {ed.type} uses 'document' but the source has no document mapping")
                elif t not in allowed:
                    p.append(f"{where}: {ed.type} {side.strip('_')} type {t} not allowed (schema says {allowed})")
                if ep != "document":
                    p.extend(f"{where}: {x}" for x in check_spec(ep.key))
            for spec in [ed.time, ed.valid_from, ed.valid_to, ed.when, *ed.props.values()]:
                if spec:
                    p.extend(f"{where}: {x}" for x in check_spec(spec))
            for prop in ed.props:
                if prop not in r.properties:
                    p.append(f"{where}: {ed.type}.{prop} not declared in schema.yaml")

    x = pack.extract
    if x.enabled:
        if not x.input:
            p.append("extract.yaml: enabled but no input")
        elif x.input.source not in source_names:
            p.append(f"extract.yaml: input source {x.input.source} not in pack.yaml")
        elif not (pack.structured.sources.get(x.input.source) and pack.structured.sources[x.input.source].document):
            p.append("extract.yaml: input source must map documents")
    for t in x.entities:
        if t not in s.entities:
            p.append(f"extract.yaml: entity type {t} not in schema.yaml")
    for r in x.relationships:
        if r not in rels:
            p.append(f"extract.yaml: relationship {r} not in schema.yaml")
    for fl in x.flags:
        if fl not in s.flags:
            p.append(f"extract.yaml: flag {fl} not in schema.yaml")
    for ex in pack.examples:
        out = ex.output
        refs = set()
        for ent in out.get("entities", []):
            refs.add(ent.get("ref"))
            if ent.get("type") not in x.entities:
                p.append(f"examples/{ex.doc_id}: entity type {ent.get('type')} not allowed in extract.yaml")
            if ent.get("quote") and ent["quote"] not in ex.text:
                p.append(f"examples/{ex.doc_id}: quote not in text: {ent['quote']!r}")
        for rel in out.get("relationships", []):
            if rel.get("type") not in x.relationships:
                p.append(f"examples/{ex.doc_id}: relationship {rel.get('type')} not allowed")
            for side in ("from", "to"):
                if rel.get(side) not in refs:
                    p.append(f"examples/{ex.doc_id}: relationship {side} ref {rel.get(side)} not an entity ref")
            if rel.get("quote") and rel["quote"] not in ex.text:
                p.append(f"examples/{ex.doc_id}: quote not in text: {rel['quote']!r}")
        for fl in out.get("flags", []):
            if fl.get("flag") not in x.flags:
                p.append(f"examples/{ex.doc_id}: flag {fl.get('flag')} not allowed")
            if fl.get("quote") and fl["quote"] not in ex.text:
                p.append(f"examples/{ex.doc_id}: quote not in text: {fl['quote']!r}")

    rv = pack.resolve
    for d in rv.derive_entities:
        if d.from_type not in s.entities or d.create_type not in s.entities:
            p.append(f"resolve.yaml: derive_entities uses unknown type ({d.from_type} -> {d.create_type})")
        if d.link not in rels:
            p.append(f"resolve.yaml: derive_entities link {d.link} not in schema.yaml")
    for si in rv.same_if:
        if si.type not in s.entities:
            p.append(f"resolve.yaml: same_if type {si.type} unknown")
        if si.shares_neighbor_via not in rels:
            p.append(f"resolve.yaml: same_if via {si.shares_neighbor_via} unknown")
    for fz in rv.fuzzy:
        if fz.type not in s.entities:
            p.append(f"resolve.yaml: fuzzy type {fz.type} unknown")
    for t, fpath in rv.aliases.items():
        if t not in s.entities:
            p.append(f"resolve.yaml: aliases for unknown type {t}")
        if not pack.path(fpath).exists():
            p.append(f"resolve.yaml: alias file {fpath} missing")
    for fpath in [rv.nicknames, rv.overrides]:
        if fpath and not pack.path(fpath).exists():
            p.append(f"resolve.yaml: file {fpath} missing")

    names = set()
    for pat in pack.patterns:
        if pat.name in names:
            p.append(f"patterns.yaml: duplicate pattern {pat.name}")
        names.add(pat.name)
        if bool(pat.template) == bool(pat.cypher):
            p.append(f"patterns.yaml: {pat.name} needs exactly one of template or cypher")
            continue
        if pat.template:
            tpl = TEMPLATES.get(pat.template)
            if not tpl:
                p.append(f"patterns.yaml: {pat.name} uses unknown template {pat.template}")
                continue
            p.extend(f"patterns.yaml: {pat.name}: {msg}" for msg in tpl.check(pat.params, s))
    for c in pack.golden.checks:
        if c.kind == "pattern_includes" and c.pattern not in names:
            p.append(f"golden.yaml: {c.name} names unknown pattern {c.pattern}")
    for t in list(pack.views.colors) + pack.views.search_types:
        if t not in nodes:
            p.append(f"views.yaml: unknown type {t}")
    return p
