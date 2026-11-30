"""照片导入：ZIP 路径校验、Pillow 解码、缩略图与内容摘要。"""
from __future__ import annotations

import hashlib
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
THUMB_DIR = DATA_DIR / "thumbs"
SAMPLE_DIR = ROOT / "assets" / "sample-photos"
SAMPLE_ZIP = SAMPLE_DIR / "frame-pick-v0.1.3-sample.zip"
MAX_ARCHIVE_BYTES = 80 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024
MAX_FILES = 200
MAX_PHOTO_BYTES = 30 * 1024 * 1024
MAX_PIXELS = 40_000_000
ALLOWED = {".jpg", ".jpeg", ".png", ".webp"}
GROUP_RE = re.compile(r"^([A-Za-z0-9]+)[_-]")


class MediaError(ValueError):
    """可展示给用户的导入错误。"""


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise MediaError(f"ZIP 含不安全路径：{name}")
    if len(path.parts) > 6:
        raise MediaError(f"ZIP 路径层级过深：{name}")
    return path


def _image_members(archive: Path) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    out: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
    try:
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            if len(members) > MAX_FILES * 2:
                raise MediaError(f"ZIP 条目过多：{len(members)}")
            total = 0
            for info in members:
                if info.is_dir():
                    continue
                path = _safe_member(info.filename)
                if "__MACOSX" in path.parts or path.name.startswith("."):
                    continue
                if path.suffix.lower() not in ALLOWED:
                    continue
                if info.file_size > MAX_PHOTO_BYTES:
                    raise MediaError(f"单张照片超过 30 MB：{path}")
                total += info.file_size
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise MediaError("ZIP 解压后超过 150 MB")
                out.append((info, path))
            if not out:
                raise MediaError("ZIP 里没有 JPG/PNG/WebP 照片")
            if len(out) > MAX_FILES:
                raise MediaError(f"照片数量 {len(out)} 超过上限 {MAX_FILES}")
    except zipfile.BadZipFile as exc:
        raise MediaError("不是有效的 ZIP 文件") from exc
    return out


def _group_for(path: PurePosixPath) -> str:
    stem = path.stem
    match = GROUP_RE.match(stem)
    if match:
        return match.group(1).upper()
    parent = path.parent.name
    return parent.upper() if parent and parent != "." else stem.upper()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _decode(source: Path, thumb: Path) -> tuple[int, int]:
    try:
        with Image.open(source) as opened:
            if opened.width * opened.height > MAX_PIXELS:
                raise MediaError(f"照片像素超过 4000 万：{source.name}")
            img = ImageOps.exif_transpose(opened).convert("RGB")
            img.thumbnail((480, 360), Image.Resampling.LANCZOS)
            thumb.parent.mkdir(parents=True, exist_ok=True)
            img.save(thumb, "JPEG", quality=82, optimize=True, progressive=True)
            return opened.width, opened.height
    except MediaError:
        raise
    except Exception as exc:  # Pillow 的异常类型随格式变化，统一转成可展示错误
        raise MediaError(f"无法读取图片 {source.name}：{exc}") from exc


def import_archive(archive: Path, record_id: str) -> list[dict[str, Any]]:
    """解压并生成缩略图；失败时清理本次目录，不覆盖任何原文件。"""
    if not archive.is_file():
        raise MediaError("没有找到上传文件")
    if archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise MediaError("ZIP 超过 80 MB")
    members = _image_members(archive)
    record_dir = UPLOAD_DIR / record_id
    thumb_dir = THUMB_DIR / record_id
    if record_dir.exists() or thumb_dir.exists():
        raise MediaError("记录目录已存在，请重试")
    record_dir.mkdir(parents=True)
    thumb_dir.mkdir(parents=True)
    photos: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(archive) as zf:
            seen_paths: set[str] = set()
            for index, (info, rel) in enumerate(members, 1):
                key = rel.as_posix().lower()
                if key in seen_paths:
                    raise MediaError(f"ZIP 内有重复路径：{rel}")
                seen_paths.add(key)
                source = record_dir / rel
                source.parent.mkdir(parents=True, exist_ok=True)
                if source.exists():
                    raise MediaError(f"目标文件已存在：{rel}")
                with zf.open(info) as src, source.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                if source.stat().st_size > MAX_PHOTO_BYTES:
                    raise MediaError(f"单张照片超过 30 MB：{rel}")
                photo_id = f"p{index:03d}"
                thumb = thumb_dir / f"{photo_id}.jpg"
                width, height = _decode(source, thumb)
                photos.append({
                    "id": photo_id,
                    "path": rel.as_posix(),
                    "filename": rel.name,
                    "group": _group_for(rel),
                    "bytes": source.stat().st_size,
                    "width": width,
                    "height": height,
                    "sha256": _sha256(source),
                    "thumb": f"/media/{record_id}/{photo_id}.jpg",
                    "rating": 0,
                    "selected": False,
                })
    except Exception:
        shutil.rmtree(record_dir, ignore_errors=True)
        shutil.rmtree(thumb_dir, ignore_errors=True)
        raise
    return photos


def import_sample(record_id: str) -> list[dict[str, Any]]:
    return import_archive(SAMPLE_ZIP, record_id)


def thumbnail_path(record_id: str, photo_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", record_id) or not re.fullmatch(r"p\d{3}", photo_id):
        raise MediaError("缩略图地址无效")
    return THUMB_DIR / record_id / f"{photo_id}.jpg"


def original_path(record_id: str, relative: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", record_id):
        raise MediaError("记录地址无效")
    rel = _safe_member(relative)
    target = (UPLOAD_DIR / record_id / rel).resolve()
    root = (UPLOAD_DIR / record_id).resolve()
    if root not in target.parents:
        raise MediaError("照片路径越界")
    return target


def sample_photos() -> list[dict[str, Any]]:
    """供落地页读取同一批本地样例照片，不创建记录。"""
    photos: list[dict[str, Any]] = []
    for index, path in enumerate(sorted(SAMPLE_DIR.glob("batch-*/*.jpg")), 1):
        with Image.open(path) as img:
            width, height = img.size
        photos.append({
            "id": f"p{index:03d}",
            "path": path.relative_to(SAMPLE_DIR).as_posix(),
            "filename": path.name,
            "group": _group_for(PurePosixPath(path.relative_to(SAMPLE_DIR).as_posix())),
            "bytes": path.stat().st_size,
            "width": width,
            "height": height,
            "sha256": _sha256(path),
            "thumb": f"/sample-media/{path.relative_to(SAMPLE_DIR).as_posix()}",
            "rating": 0,
            "selected": False,
        })
    return photos
