"""真实 ZIP、缩略图、同名路径与选片闭环的测试。"""
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from frame_pick.adapters import media
from frame_pick.adapters.db import store
from frame_pick.domain.selection import build_result
from frame_pick.iface.web import app


@pytest.fixture()
def media_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(media, "THUMB_DIR", tmp_path / "thumbs")
    return tmp_path


def test_sample_archive_has_real_decodable_photos(media_dirs):
    photos = media.import_sample("a1b2c3d4e5f6")
    result = build_result(photos, source="样例", archive_name=media.SAMPLE_ZIP.name)
    assert len(photos) == len(result["photos"]) == 13
    assert [g["name"] for g in result["groups"]] == ["S1", "S2", "S3", "S4"]
    assert [len(g["photos"]) for g in result["groups"]] == [4, 3, 3, 3]
    assert sum(1 for p in photos if p["same_name"]) == 2
    assert sum(1 for p in photos if p["same_content"]) == 0
    thumb = media.thumbnail_path("a1b2c3d4e5f6", "p001")
    assert thumb.is_file()
    with Image.open(thumb) as img:
        assert img.format == "JPEG"
        assert img.width <= 480 and img.height <= 360
    original = media.original_path("a1b2c3d4e5f6", photos[0]["path"])
    assert original.is_file() and original.stat().st_size == photos[0]["bytes"]


def test_zip_slip_and_corrupt_image_are_rejected_and_cleaned(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(media, "THUMB_DIR", tmp_path / "thumbs")
    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("../evil.jpg", b"not an image")
    with pytest.raises(media.MediaError, match="不安全路径"):
        media.import_archive(slip, "bbbbbbbbbbbb")
    assert not (tmp_path / "uploads" / "bbbbbbbbbbbb").exists()
    assert not (tmp_path / "thumbs" / "bbbbbbbbbbbb").exists()

    corrupt = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(corrupt, "w") as zf:
        zf.writestr("batch-a/S1_01.jpg", b"not an image")
    with pytest.raises(media.MediaError, match="无法读取图片"):
        media.import_archive(corrupt, "cccccccccccc")
    assert not (tmp_path / "uploads" / "cccccccccccc").exists()
    assert not (tmp_path / "thumbs" / "cccccccccccc").exists()


def test_web_photo_flow_select_rate_finalize(media_dirs):
    client = TestClient(app)
    response = client.post("/app/sample", follow_redirects=False)
    assert response.status_code == 303
    url = response.headers["location"]
    record_id = url.rsplit("/", 1)[-1]
    detail = client.get(url)
    assert detail.status_code == 200
    assert detail.text.count("photo-card") == 13
    assert "同名文件 · 按路径区分" in detail.text
    assert client.get(f"/media/{record_id}/p001.jpg").status_code == 200
    assert client.get(f"/photo/{record_id}/p001").status_code == 200
    assert client.get(f"/app/records/{record_id}.csv").text.startswith("group,filename,path,width,height")

    revision = store.get(record_id)["result"]["revision"]
    rate = client.post(f"/app/records/{record_id}/decide",
                       data={"photo_id": "p001", "action": "rate", "rating": "4",
                             "expected_revision": str(revision)}, follow_redirects=False)
    assert rate.status_code == 303
    assert store.get(record_id)["result"]["photos"][0]["rating"] == 4

    revision = store.get(record_id)["result"]["revision"]
    stale = client.post(f"/app/records/{record_id}/decide",
                        data={"photo_id": "p001", "action": "select", "expected_revision": str(revision - 1)})
    assert stale.status_code == 409

    for group in store.get(record_id)["result"]["groups"]:
        photo_id = group["photos"][0]["id"]
        revision = store.get(record_id)["result"]["revision"]
        picked = client.post(f"/app/records/{record_id}/decide",
                             data={"photo_id": photo_id, "action": "select",
                                   "expected_revision": str(revision)}, follow_redirects=False)
        assert picked.status_code == 303

    revision = store.get(record_id)["result"]["revision"]
    locked = client.post(f"/app/records/{record_id}/finalize",
                         data={"expected_revision": str(revision)}, follow_redirects=False)
    assert locked.status_code == 303
    current = store.get(record_id)["result"]
    assert current["finalized"] is True and current["status"] == "ok"
    assert sum(1 for p in current["photos"] if p["selected"]) == 4
    assert "已锁定" in client.get(url).text


def test_finalize_with_missing_group_returns_400(media_dirs):
    client = TestClient(app)
    response = client.post("/app/sample", follow_redirects=False)
    url = response.headers["location"]
    record_id = url.rsplit("/", 1)[-1]
    revision = store.get(record_id)["result"]["revision"]
    response = client.post(f"/app/records/{record_id}/finalize",
                           data={"expected_revision": str(revision)})
    assert response.status_code == 400
    assert "还有组未选交付张" in response.text


def test_bad_uploads_return_400(media_dirs):
    client = TestClient(app)
    assert client.post("/app/import", files={"archive": ("x.txt", b"hello", "text/plain")},
                       follow_redirects=False).status_code == 400
    assert client.post("/app/import", files={"archive": ("x.zip", b"notzip", "application/zip")},
                       follow_redirects=False).status_code == 400


def test_sample_zip_can_be_uploaded_as_real_zip(media_dirs):
    client = TestClient(app)
    content = Path(media.SAMPLE_ZIP).read_bytes()
    response = client.post("/app/import", files={"archive": ("sample.zip", content, "application/zip")},
                           follow_redirects=False)
    assert response.status_code == 303
    url = response.headers["location"]
    detail = client.get(url)
    assert detail.status_code == 200 and detail.text.count("photo-card") == 13
