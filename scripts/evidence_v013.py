"""v0.1.3 UI 证据：本机真实服务 + Edge 无头浏览器。

手机尺寸、CDP 延迟和录屏都是浏览器模拟，不是手机真机或真实运营商网络。
"""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
import struct
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8030"
SHOTS = ROOT / "assets" / "shots"
EVIDENCE = ROOT / "assets" / "evidence"
VIDEO_DIR = ROOT / "data" / "frame-pick-v013-video"
CSV_OUT = ROOT / "assets" / "frame-pick-delivery-v0.1.3.csv"
MD_OUT = ROOT / "assets" / "frame-pick-delivery-v0.1.3.md"

SHOTS.mkdir(parents=True, exist_ok=True)
EVIDENCE.mkdir(parents=True, exist_ok=True)
shutil.rmtree(VIDEO_DIR, ignore_errors=True)
VIDEO_DIR.mkdir(parents=True, exist_ok=True)
for old in SHOTS.glob("frame-pick-v0.1.3-*"):
    old.unlink()

shots: list[dict[str, object]] = []
checks: dict[str, object] = {}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return 0, 0
    return struct.unpack(">II", data[16:24])


def shot(page, name: str, full_page: bool = False) -> Path:
    path = SHOTS / f"frame-pick-v0.1.3-{name}.png"
    page.screenshot(path=str(path), full_page=full_page)
    width, height = png_size(path)
    shots.append({
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "width": width,
        "height": height,
    })
    return path


def shot_cdp(page, name: str) -> Path:
    """在请求挂起、页面导航尚未完成时截图；普通 screenshot 会等页面稳定。"""
    path = SHOTS / f"frame-pick-v0.1.3-{name}.png"
    session = page.context.new_cdp_session(page)
    data = session.send("Page.captureScreenshot", {"format": "png"})["data"]
    path.write_bytes(base64.b64decode(data))
    width, height = png_size(path)
    shots.append({
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "width": width,
        "height": height,
    })
    return path


def page_facts(page) -> dict[str, object]:
    return page.evaluate("""
    () => {
      const imgs = [...document.querySelectorAll('img')];
      const cards = document.querySelectorAll('.photo-card');
      const groups = document.querySelectorAll('.photo-group');
      const same = document.querySelectorAll('.warn-badge');
      const loaded = imgs.filter(img => img.complete && img.naturalWidth > 0).length;
      const bad = imgs.filter(img => !(img.complete && img.naturalWidth > 0)).map(img => img.getAttribute('src'));
      const touch = [...document.querySelectorAll('.btn, .text-btn, .star, .dropzone, .record-row')]
        .map(el => { const r = el.getBoundingClientRect();
          return {text: (el.textContent || '').trim().slice(0, 24), width: Math.round(r.width * 10) / 10,
                  height: Math.round(r.height * 10) / 10, cls: el.className}; })
        .filter(x => x.width > 0 && x.height > 0);
      return {
        url: location.href,
        title: document.title,
        photo_cards: cards.length,
        groups: groups.length,
        same_name_badges: same.length,
        images: imgs.length,
        images_loaded: loaded,
        images_bad: bad,
        touch_targets: touch,
        top_text: (document.querySelector('h1')?.textContent || '').trim(),
      };
    }
    """)


def touch_min(page) -> dict[str, object]:
    return page.evaluate("""
    () => {
      const els = [...document.querySelectorAll('.btn, .text-btn, .star, .dropzone')];
      const bad = els.map(el => { const r = el.getBoundingClientRect();
        return {text:(el.textContent||'').trim().slice(0,20), w:r.width, h:r.height}; })
        .filter(x => x.w > 0 && x.h > 0 && (x.w < 43.5 || x.h < 43.5));
      return {count: els.length, bad};
    }
    """)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    browser_version = browser.version

    desktop = browser.new_context(viewport={"width": 1280, "height": 1000}, device_scale_factor=1)
    page = desktop.new_page()

    page.goto(BASE + "/", wait_until="networkidle")
    shot(page, "landing-1280")
    checks["landing"] = page_facts(page)

    page.goto(BASE + "/app", wait_until="networkidle")
    page.wait_for_timeout(200)
    shot(page, "workbench-1280", full_page=True)
    checks["workbench"] = page_facts(page)

    with page.expect_response(lambda r: r.request.method == "POST" and "/app/sample" in r.url) as sample_resp:
        page.locator('button[formaction="/app/sample"]').click()
    sample_status = sample_resp.value.status
    page.wait_for_selector(".photo-group", timeout=15000)
    record_url = page.url
    record_id = record_url.rsplit("/", 1)[-1]
    shot(page, "result-1280", full_page=True)
    checks["result"] = page_facts(page)
    checks["sample_import_status"] = sample_status

    page.locator(".compare-btn").first.click()
    page.wait_for_selector("#compareDialog[open]")
    page.wait_for_timeout(300)
    shot(page, "compare-1280")
    checks["compare_open"] = page.locator("#compareDialog").evaluate("el => el.open")
    page.locator("#closeCompare").click()

    page.locator("#p-p001 .star").nth(3).click()
    page.wait_for_load_state("networkidle")
    checks["rating_p001"] = page.locator("#p-p001 .star-display").inner_text()

    for group in ("S1", "S2", "S3", "S4"):
        page.locator(f"#g-{group} .select-form button").first.click()
        page.wait_for_load_state("networkidle")
    page.wait_for_timeout(200)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(250)
    shot(page, "selected-1280")
    checks["after_select"] = page_facts(page)
    checks["selected_deliver_bar"] = page.locator(".deliver-bar").inner_text()

    page.locator(".deliver-bar button").click()
    page.wait_for_load_state("networkidle")
    page.wait_for_selector(".badge.ok", timeout=10000)
    shot(page, "final-1280")
    checks["after_finalize"] = page_facts(page)
    checks["final_deliver_bar"] = page.locator(".deliver-bar").inner_text()

    # 两个页面拿同一 revision：A 先评分，B 再提交必须 409。
    page.goto(BASE + "/app", wait_until="networkidle")
    page.locator('button[formaction="/app/sample"]').click()
    page.wait_for_selector(".photo-group", timeout=15000)
    stale_url = page.url
    stale_rid = stale_url.rsplit("/", 1)[-1]
    old_revision = page.locator('input[name="expected_revision"]').first.input_value()
    page_b = desktop.new_page()
    page_b.goto(stale_url, wait_until="networkidle")
    page.locator("#p-p001 .star").nth(4).click()
    page.wait_for_load_state("networkidle")
    page_b.locator("#g-S1 .select-form button").first.click()
    page_b.wait_for_selector('[role="alert"]', timeout=10000)
    page_b.wait_for_timeout(400)
    shot(page_b, "stale-409-1280")
    checks["stale_409"] = {
        "record": stale_rid,
        "old_revision": old_revision,
        "alert": page_b.locator('[role="alert"]').inner_text(),
    }
    page_b.close()

    desktop.close()

    # 手机主流程 + 录屏。
    mobile = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
        device_scale_factor=1, record_video_dir=str(VIDEO_DIR),
        record_video_size={"width": 390, "height": 844},
    )
    mp = mobile.new_page()
    mp.goto(BASE + "/", wait_until="networkidle")
    shot(mp, "landing-390")
    mp.goto(BASE + "/app", wait_until="networkidle")
    shot(mp, "workbench-390")
    checks["mobile_workbench"] = page_facts(mp)

    mp.locator('button[formaction="/app/sample"]').click()
    mp.wait_for_selector(".photo-group", timeout=15000)
    shot(mp, "result-390")
    checks["mobile_result"] = page_facts(mp)
    checks["mobile_touch_result"] = touch_min(mp)

    mp.locator(".compare-btn").first.click()
    mp.wait_for_selector("#compareDialog[open]")
    mp.wait_for_timeout(250)
    shot(mp, "compare-390")
    mp.locator("#closeCompare").click()

    mp.locator("#p-p001 .star").nth(3).click()
    mp.wait_for_load_state("networkidle")
    shot(mp, "rated-390")
    for group in ("S1", "S2", "S3", "S4"):
        mp.locator(f"#g-{group} .select-form button").first.click()
        mp.wait_for_load_state("networkidle")
    mp.evaluate("window.scrollTo(0, 0)")
    mp.locator("#g-S1").scroll_into_view_if_needed()
    mp.wait_for_timeout(250)
    shot(mp, "selected-390")
    mp.locator(".deliver-bar button").click()
    mp.wait_for_load_state("networkidle")
    mp.wait_for_selector(".badge.ok", timeout=10000)
    mobile_final_url = mp.url.split("?")[0]
    shot(mp, "final-390")
    checks["mobile_final"] = page_facts(mp)

    # 44px 触区在最终锁定态再量一遍。
    checks["mobile_touch_final"] = touch_min(mp)

    # 360 窄屏。
    mp.set_viewport_size({"width": 360, "height": 800})
    mp.goto(BASE + "/app", wait_until="networkidle")
    shot(mp, "workbench-360")

    # 390×520 键盘焦点。
    mp.set_viewport_size({"width": 390, "height": 520})
    mp.goto(BASE + "/app", wait_until="networkidle")
    mp.locator("#archive").focus()
    mp.wait_for_timeout(250)
    shot(mp, "focus-390")
    checks["focus_target"] = mp.evaluate("() => document.activeElement?.id || ''")

    # 400：坏 ZIP 的临时文件，去工作台走真实上传。
    bad_zip = ROOT / "data" / "bad-sample-v013.zip"
    bad_zip.write_bytes(b"not a zip")
    mp.set_viewport_size({"width": 390, "height": 844})
    mp.goto(BASE + "/app", wait_until="networkidle")
    mp.set_input_files("#archive", str(bad_zip))
    with mp.expect_response(lambda r: r.request.method == "POST" and "/app/import" in r.url) as bad_resp:
        mp.locator('button[type="submit"]:not([formaction])').click()
    mp.wait_for_selector('[role="alert"]', timeout=10000)
    mp.wait_for_timeout(300)
    shot(mp, "bad-zip-400-390")
    checks["bad_zip"] = {"status": bad_resp.value.status, "alert": mp.locator('[role="alert"]').inner_text()}

    # 1.2 秒响应延迟下的按钮忙态；Playwright 模拟，不是真实运营商网络。
    slow_page = mobile.new_page()
    def slow_sample(route):
        time.sleep(1.2)
        route.continue_()
    slow_page.route("**/app/sample", slow_sample)
    slow_page.goto(BASE + "/app", wait_until="networkidle")
    slow_page.evaluate("document.querySelector('button[formaction=\"/app/sample\"]').scrollIntoView({block: 'center'})")
    slow_page.wait_for_timeout(200)
    busy_state = slow_page.evaluate("""
    () => {
      const button = document.querySelector('button[formaction="/app/sample"]');
      button.click();
      return {text: button.textContent.trim(), disabled: button.disabled};
    }
    """)
    time.sleep(0.35)
    shot_cdp(slow_page, "busy-slow-390")
    checks["busy_text"] = busy_state["text"]
    checks["busy_disabled"] = busy_state["disabled"]
    slow_page.wait_for_selector(".photo-group", timeout=30000)
    slow_page.close()

    # 真实导出，取手机这张已锁定记录的 CSV/Markdown。
    mp.goto(BASE + "/app/records", wait_until="networkidle")
    shot(mp, "records-390")
    mp.goto(mobile_final_url, wait_until="networkidle")
    with mp.expect_download() as csv_dl:
        mp.locator('a[href$=".csv"]').click()
    csv_dl.value.save_as(str(CSV_OUT))
    with mp.expect_download() as md_dl:
        mp.locator('a[href$=".md"]').click()
    md_dl.value.save_as(str(MD_OUT))
    checks["exports"] = {"csv": CSV_OUT.stat().st_size, "md": MD_OUT.stat().st_size,
                         "record": mobile_final_url.rsplit("/", 1)[-1],
                         "selected_rows": sum(1 for line in CSV_OUT.read_text(encoding="utf-8").splitlines()[1:]
                                              if line.split(",")[7] == "1")}

    mobile.close()

    # 关闭浏览器前拍下录屏文件路径；主流程页面通常是最长的一段。
    videos = sorted(VIDEO_DIR.glob("*.webm"), key=lambda path: path.stat().st_size, reverse=True)
    video_path = ROOT / "assets" / "frame-pick-v0.1.3-mobile-flow.webm"
    if videos:
        shutil.copyfile(videos[0], video_path)

    evidence = {
        "product": "Frame Pick",
        "version": "v0.1.3",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "browser": {"engine": "Chromium", "channel": "msedge", "version": browser_version, "headless": True},
        "server": BASE,
        "device_note": "390×844 手机、360 窄屏、390×520 焦点和 1.2s 响应延迟均为 Playwright 模拟，不是手机真机或真实运营商网络。",
        "sample_note": "13 张实际 JPG，4 张生成图各裁 3 种构图模拟连拍；batch-b/S1_01.jpg 同名不同路径。不是客户素材。",
        "record_id": record_id,
        "sample_import_status": sample_status,
        "checks": checks,
        "shots": shots,
        "video": {"path": str(video_path.relative_to(ROOT)), "bytes": video_path.stat().st_size if video_path.exists() else 0},
    }
    (EVIDENCE / "frame-pick-v0.1.3-ui.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"shots": len(shots), "record": record_id, "video": video_path.exists(),
                      "stale": checks.get("stale_409"), "bad_zip": checks.get("bad_zip")}, ensure_ascii=False))
    browser.close()
