"""HTTP API tests with a fake Blender runner (no Blender needed)."""

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from furniture_ingest.api import create_app
from furniture_ingest.blender.runner import ItemResult
from furniture_ingest.config import Settings
from tests.test_validation import GOOD_FACTS


class FakeBlender:
    """Writes the expected output files and returns measured facts for a 1.6 x 0.9 x 0.75 m
    table, so the real pipeline code runs end to end."""

    def __init__(self, settings):
        self.settings = settings

    def to_blender_path(self, path: Path) -> str:
        return str(path)

    def run(self, action, items):
        out = {}
        for item in items:
            if action == "generate":
                for key in ("blend_path", "glb_path", "obj_path", "fbx_path", "thumbnail_path"):
                    if item.get(key):
                        Path(item[key]).parent.mkdir(parents=True, exist_ok=True)
                        Path(item[key]).write_bytes(b"fake")
                if item.get("obj_path"):  # Blender writes the material library next to it
                    Path(item["obj_path"]).with_suffix(".mtl").write_text("newmtl oak\n")
                data = {"triangle_count": 972, "timings": {"blender.build": 0.01}}
            else:
                data = {"facts": GOOD_FACTS}
            out[item["sku"]] = ItemResult(item["sku"], True, 1, data)
        return out


@pytest.fixture
def client(tmp_path):
    settings = Settings(db_path=tmp_path / "api.db", output_dir=tmp_path / "assets")
    with TestClient(create_app(settings, FakeBlender)) as c:
        yield c


TABLE = {"sku": "TBL-OAK-160", "name": "Oak Table", "category": "table",
         "width": 160, "depth": 90, "height": 75, "unit": "cm", "material": "oak"}  # fmt: skip


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_submit_then_poll_then_download(client):
    resp = client.post("/products", json=TABLE)
    assert resp.status_code == 202
    assert resp.json()["status_url"] == "/products/TBL-OAK-160"

    # TestClient runs background tasks before returning, so processing is done here.
    status = client.get("/products/TBL-OAK-160").json()
    assert status["status"] == "validated"
    assert status["dimensions_m"] == {"width": 1.6, "depth": 0.9, "height": 0.75}
    assert status["asset"]["failed_checks"] == []

    report = client.get("/products/TBL-OAK-160/report").json()
    assert report["status"] == "pass"
    glb = client.get("/products/TBL-OAK-160/glb")
    assert glb.status_code == 200
    assert glb.headers["content-type"] == "model/gltf-binary"

    assert status["asset"]["links"]["obj"] == "/products/TBL-OAK-160/obj"
    obj = client.get("/products/TBL-OAK-160/obj")
    assert obj.status_code == 200
    assert obj.headers["content-type"] == "application/zip"
    assert "TBL-OAK-160_obj.zip" in obj.headers["content-disposition"]
    names = zipfile.ZipFile(io.BytesIO(obj.content)).namelist()
    assert sorted(names) == ["TBL-OAK-160.mtl", "TBL-OAK-160.obj"]

    assert status["asset"]["links"]["fbx"] == "/products/TBL-OAK-160/fbx"
    fbx = client.get("/products/TBL-OAK-160/fbx")
    assert fbx.status_code == 200
    assert 'filename="TBL-OAK-160.fbx"' in fbx.headers["content-disposition"]


def test_options_lists_form_choices(client):
    options = client.get("/options").json()
    assert options["categories"] == ["table", "chair", "shelf", "sofa"]
    assert "cm" in options["units"]
    assert options["plausible_ranges_m"]["table"]["height"] == [0.3, 1.2]
    assert options["variants"]["chair"] == ["classic", "armchair"]
    assert options["leg_styles"] == ["square", "tapered", "turned"]
    assert "shelf" not in options["leg_style_categories"]


def test_armchair_variant_is_stored_and_reported(client):
    chair = {"sku": "AC-1", "name": "Armchair", "category": "chair", "width": 60,
             "depth": 55, "height": 90, "unit": "cm", "variant": "armchair",
             "leg_style": "turned"}  # fmt: skip
    assert client.post("/products", json=chair).status_code == 202
    status = client.get("/products/AC-1").json()
    assert (status["variant"], status["leg_style"]) == ("armchair", "turned")


def test_invalid_product_lists_every_field_error(client):
    resp = client.post("/products", json={**TABLE, "unit": "furlongs", "height": -1})
    assert resp.status_code == 422
    fields = {e["field"]: e["code"] for e in resp.json()["detail"]}
    assert fields == {"unit": "unsupported", "height": "not_positive"}


def test_unknown_sku_and_missing_files(client):
    assert client.get("/products/NOPE").status_code == 404
    assert client.get("/products/NOPE/glb").status_code == 404
    assert client.get("/products/NOPE/obj").status_code == 404
    assert client.get("/products/NOPE/fbx").status_code == 404


def test_web_panel_served_when_built(tmp_path):
    web = tmp_path / "dist"
    web.mkdir()
    (web / "index.html").write_text("<div id=root></div>")
    settings = Settings(db_path=tmp_path / "a.db", output_dir=tmp_path / "out", web_dir=web)
    with TestClient(create_app(settings, FakeBlender)) as c:
        assert "id=root" in c.get("/").text
        assert c.get("/health").json()["status"] == "ok"  # API routes still win


def test_no_web_panel_when_not_built(tmp_path):
    settings = Settings(db_path=tmp_path / "a.db", output_dir=tmp_path / "out",
                        web_dir=tmp_path / "missing")  # fmt: skip
    with TestClient(create_app(settings, FakeBlender)) as c:
        assert c.get("/").status_code == 404
