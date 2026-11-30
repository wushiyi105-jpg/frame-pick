"""发布前复算：样例 ZIP、导出清单、UI 证据和录屏。"""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "assets" / "sample-photos"
ZIP_PATH = SAMPLES / "frame-pick-v0.1.3-sample.zip"
UI = ROOT / "assets" / "evidence" / "frame-pick-v0.1.3-ui.json"
CSV = ROOT / "assets" / "frame-pick-delivery-v0.1.3.csv"
VIDEO = ROOT / "assets" / "frame-pick-v0.1.3-mobile-flow.webm"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    manifest = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["photos"] == 13 and manifest["same_name"] == 2
    with zipfile.ZipFile(ZIP_PATH) as archive:
        names = archive.namelist()
        assert len(names) == 13, names
        assert "batch-a/S1_01.jpg" in names and "batch-b/S1_01.jpg" in names
    csv_lines = CSV.read_text(encoding="utf-8").splitlines()
    assert csv_lines[0].startswith("group,filename,path,width,height,bytes,rating,selected,sha256")
    assert len(csv_lines) == 14
    assert sum(1 for line in csv_lines[1:] if line.split(",")[7] == "1") == 4
    ui = json.loads(UI.read_text(encoding="utf-8"))
    assert ui["record_id"] and ui["checks"]["busy_text"] == "正在导入…"
    assert ui["checks"]["stale_409"]["alert"] == "页面已更新，请刷新后再提交"
    assert ui["checks"]["bad_zip"]["status"] == 400
    assert len(ui["shots"]) == 19
    assert all((ROOT / "assets" / "shots" / item["name"]).is_file() for item in ui["shots"])
    size = VIDEO.stat().st_size
    print(json.dumps({"zip_sha256": sha256(ZIP_PATH), "csv_sha256": sha256(CSV),
                      "video_bytes": size, "shots": len(ui["shots"]),
                      "photos": 13, "selected": 4}, ensure_ascii=False))


if __name__ == "__main__":
    main()
