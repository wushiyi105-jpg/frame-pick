"""把本地样例照片目录重新打包成可复现的 ZIP，并写出 manifest。

样例来源是 4 张生成图，每张裁 3 种构图；batch-b 另有一张同名不同内容的文件。
脚本只打包 batch-a/ 与 batch-b/，不把 base 原图带进发布包。
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "assets" / "sample-photos"
ZIP_PATH = SAMPLES / "frame-pick-v0.1.3-sample.zip"
MANIFEST = SAMPLES / "manifest.json"
STAMP = (2026, 11, 30, 0, 0, 0)


def sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def main() -> None:
    files = sorted(SAMPLES.glob("batch-*/*.jpg"))
    if not files:
        raise SystemExit("没有 batch-* 样例照片")
    rows = []
    for path in files:
        with Image.open(path) as image:
            width, height = image.size
        rows.append({
            "path": path.relative_to(SAMPLES).as_posix(),
            "filename": path.name,
            "bytes": path.stat().st_size,
            "width": width,
            "height": height,
            "sha256": sha256(path),
        })
    names = [row["filename"] for row in rows]
    groups: dict[str, int] = {}
    for row in rows:
        groups[row["filename"].split("_")[0]] = groups.get(row["filename"].split("_")[0], 0) + 1
    manifest = {
        "generated": "2026-11-30",
        "note": "同一张生成图的三种裁切模拟连拍；batch-b/S1_01.jpg 与 batch-a/S1_01.jpg 同名不同路径、不同内容",
        "photos": len(rows),
        "groups": groups,
        "same_name": sum(1 for name in names if names.count(name) > 1),
        "rows": rows,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for row in rows:
            info = zipfile.ZipInfo(row["path"], date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, (SAMPLES / row["path"]).read_bytes())
    print(json.dumps({"zip": ZIP_PATH.name, "bytes": ZIP_PATH.stat().st_size,
                      "photos": len(rows), "groups": groups,
                      "same_name": manifest["same_name"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
