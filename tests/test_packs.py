import re
from pathlib import Path

import pytest

from kg.pack import PackError, load_pack

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["childcare", "enron"])
def test_shipped_packs_validate(name):
    pk = load_pack(name)
    assert pk.name == name


def test_engine_never_names_a_use_case():
    """The engine must stay generic: no pack's types or names in kg/."""
    words = set()
    for name in ["childcare", "enron"]:
        pk = load_pack(name)
        words |= {name}
        words |= set(pk.schema_.entities) | set(pk.schema_.relationships) | set(pk.schema_.documents)
    generic = {"Document"}
    words -= generic
    hits = []
    for f in (ROOT / "kg").rglob("*.py"):
        text = f.read_text()
        for w in words:
            if re.search(rf"\b{re.escape(w)}\b", text):
                hits.append(f"{f.name}: {w}")
    assert not hits, hits


def test_broken_pack_reports_problems(tmp_path, monkeypatch):
    import shutil

    src = ROOT / "packs" / "childcare"
    dst = tmp_path / "packs" / "broken"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("data"))
    (dst / "pack.yaml").write_text((dst / "pack.yaml").read_text().replace("name: childcare", "name: broken"))
    pat = (dst / "patterns.yaml").read_text()
    (dst / "patterns.yaml").write_text(pat.replace("CLAIMED_FOR", "CLAIMED_FORR", 1))
    monkeypatch.setenv("KG_PACKS_DIR", str(tmp_path / "packs"))
    with pytest.raises(PackError) as e:
        load_pack("broken")
    assert e.value.problems
