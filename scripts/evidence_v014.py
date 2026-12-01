"""v0.1.4 设置页 UI 证据：本机真实服务 + Edge 无头浏览器。

桌面 1280 与手机 390 都是 Playwright CSS 视口模拟，不是手机真机。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8034"
RUNTIME = ROOT / "data" / "ui-v014"
SHOTS = ROOT / "assets" / "shots"
EVIDENCE = ROOT / "assets" / "evidence"
SHOTS.mkdir(parents=True, exist_ok=True)
EVIDENCE.mkdir(parents=True, exist_ok=True)
shutil.rmtree(RUNTIME, ignore_errors=True)
RUNTIME.mkdir(parents=True, exist_ok=True)
DB = RUNTIME / "frame-pick-v014.db"
SETTINGS = RUNTIME / "settings.json"
for path in SHOTS.glob("frame-pick-v0.1.4-settings-*.png*"):
    path.unlink()

shots: list[dict[str, object]] = []
checks: dict[str, object] = {}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return 0, 0
    return struct.unpack(">II", data[16:24])


def shot(page, name: str) -> Path:
    path = SHOTS / f"frame-pick-v0.1.4-settings-{name}.png"
    page.screenshot(path=str(path), full_page=False)
    width, height = png_size(path)
    shots.append({
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "width": width,
        "height": height,
    })
    return path


def wait_server() -> None:
    deadline = time.time() + 40
    last = ""
    while time.time() < deadline:
        try:
            response = httpx.get(BASE + "/app/settings", timeout=2)
            if response.status_code == 200:
                return
            last = f"HTTP {response.status_code}"
        except Exception as exc:  # noqa: BLE001 - readiness probe
            last = repr(exc)
        time.sleep(0.4)
    raise RuntimeError(f"server did not become ready: {last}")


def page_facts(page) -> dict[str, object]:
    return page.evaluate("""
    () => ({
      url: location.href,
      title: document.title,
      viewport: {width: innerWidth, height: innerHeight},
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      footer: document.querySelector('footer')?.innerText || '',
      notice: document.querySelector('[role="status"]')?.innerText || '',
      displayName: document.querySelector('input[name="display_name"]')?.value || '',
      unit: document.querySelector('input[name="unit"]')?.value || '',
      bodyText: document.body.innerText,
    })
    """)


def fill_and_save(page, display_name: str, unit: str) -> str:
    page.fill('input[name="display_name"]', display_name)
    page.fill('input[name="unit"]', unit)
    page.click('button[type="submit"]')
    page.wait_for_url("**/app/settings?saved=1", timeout=10000)
    page.wait_for_selector('[role="status"]', timeout=5000)
    return page.url


def main() -> None:
    env = os.environ.copy()
    env.update({
        "FRAME_PICK_DB": str(DB),
        "FRAME_PICK_SETTINGS": str(SETTINGS),
        "FRAME_PICK_SECRET": "3fM3nT0oO0m4E4rW2sV6xY8aA0cC2eE4gG6iI8kK0mM=",
        "PYTHONUNBUFFERED": "1",
    })
    log = (RUNTIME / "uvicorn.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "frame_pick.iface.web:app", "--host", "127.0.0.1", "--port", "8034"],
        cwd=str(ROOT),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_server()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            desktop = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
            page = desktop.new_page()
            page.goto(BASE + "/app/settings", wait_until="networkidle")
            shot(page, "1280-initial")
            initial = page_facts(page)
            checks["desktop_initial"] = {
                "footer_has_v014": "v0.1.4" in str(initial["footer"]),
                "notice_absent": initial["notice"] == "",
                "display_name": initial["displayName"],
                "unit": initial["unit"],
                "no_horizontal_overflow": initial["scrollWidth"] == initial["clientWidth"],
            }

            saved_url = fill_and_save(page, "小米", "张")
            page.wait_for_timeout(250)
            saved = page_facts(page)
            settings_after_desktop = json.loads(SETTINGS.read_text("utf-8"))
            shot(page, "1280-saved")
            checks["desktop_saved"] = {
                "url": saved_url,
                "notice": saved["notice"],
                "display_name": saved["displayName"],
                "unit": saved["unit"],
                "settings_file": {
                    "display_name": settings_after_desktop.get("display_name"),
                    "unit": settings_after_desktop.get("unit"),
                },
                "no_horizontal_overflow": saved["scrollWidth"] == saved["clientWidth"],
            }

            page.goto(BASE + "/app/settings", wait_until="networkidle")
            refreshed = page_facts(page)
            shot(page, "1280-refreshed")
            checks["desktop_refreshed"] = {
                "notice_absent": refreshed["notice"] == "",
                "display_name": refreshed["displayName"],
                "unit": refreshed["unit"],
                "no_horizontal_overflow": refreshed["scrollWidth"] == refreshed["clientWidth"],
            }

            mobile = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            mp = mobile.new_page()
            mp.goto(BASE + "/app/settings", wait_until="networkidle")
            mobile_initial = page_facts(mp)
            mobile_saved_url = fill_and_save(mp, "小米手机", "组")
            mp.wait_for_timeout(250)
            mobile_saved = page_facts(mp)
            settings_after_mobile = json.loads(SETTINGS.read_text("utf-8"))
            shot(mp, "390-saved")
            checks["mobile_saved"] = {
                "url": mobile_saved_url,
                "notice": mobile_saved["notice"],
                "display_name": mobile_saved["displayName"],
                "unit": mobile_saved["unit"],
                "settings_file": {
                    "display_name": settings_after_mobile.get("display_name"),
                    "unit": settings_after_mobile.get("unit"),
                },
                "viewport": mobile_saved["viewport"],
                "dpr": 2,
                "no_horizontal_overflow": mobile_saved["scrollWidth"] == mobile_saved["clientWidth"],
                "initial_no_horizontal_overflow": mobile_initial["scrollWidth"] == mobile_initial["clientWidth"],
            }
            mobile.close()
            desktop.close()
            browser_version = browser.version
            browser.close()

        evidence = {
            "product": "Frame Pick",
            "version": "v0.1.4",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "browser": {"engine": "Chromium", "channel": "msedge", "version": browser_version, "headless": True},
            "server": BASE,
            "device_note": "1280×900 桌面与 390×844/DPR 2 手机均为 Playwright CSS 视口模拟，不是手机真机。",
            "runtime": {"db": str(DB.relative_to(ROOT)), "settings": str(SETTINGS.relative_to(ROOT))},
            "checks": checks,
            "shots": shots,
            "summary": {
                "passed": sum(1 for group in checks.values() if all(
                    value is True for key, value in group.items() if key not in {"url", "notice", "display_name", "unit", "settings_file", "viewport", "dpr"}
                )),
                "groups": len(checks),
            },
        }
        out = EVIDENCE / "frame-pick-v0.1.4-settings-ui.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "shots": len(shots),
            "evidence": str(out.relative_to(ROOT)),
            "evidence_sha256": sha256(out),
            "checks": checks,
        }, ensure_ascii=False, indent=2))
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        log.close()


if __name__ == "__main__":
    main()
