from fastapi.testclient import TestClient

from kg.app import create_app
from kg.pack import load_pack
from kg.pipeline import run_all


def test_search_entity_document_and_path(enron_fixture):
    pk = load_pack("enron")
    run_all(pk, log=lambda *a, **k: None)
    c = TestClient(create_app(pk))
    assert c.get("/").status_code == 200
    hits = c.get("/api/search", params={"q": "jeff hale"}).json()
    assert any(e["id"] == "Person:jeffrey.hale" for e in hits["entities"])
    ent = c.get("/api/entity/Person:jeffrey.hale").json()
    assert ent["merges"]
    p = c.get("/api/path", params={"a": "Dana Marsh", "b": "Nate Cole"}).json()
    assert p
