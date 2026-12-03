from fastapi.testclient import TestClient

from frame_pick.app import review_task
from frame_pick.iface.config import PRODUCT
from frame_pick.iface.web import app


def test_review_task_page_renders_when_task_pauses():
    client = TestClient(app)
    state = review_task.new_task(
        {"id": "FRAME-TASK-1", "created_at": "2026-12-03T00:00:00+00:00"},
        {"base_url": "https://example.com/v1", "model": "fake-model", "api_key": "sk-test"},
        "frame-task-page",
    )
    review_task.create_task(state)
    page = client.get(f"/app/review-tasks/{state['task_id']}")
    assert page.status_code == 200
    assert "取帧复核任务" in page.text
    assert "本次请求目的地" in page.text
    assert "恢复并继续" in page.text or "继续推进" in page.text


def test_landing_and_workbench():
    client = TestClient(app)
    home = client.get("/")
    assert home.status_code == 200
    assert 'Frame Pick' in home.text
    assert "真实样例的结果" in home.text
    assert client.get("/app").status_code == 200


def test_run_detail_export_and_settings():
    client = TestClient(app)
    response = client.post("/app/run", data=PRODUCT["sample"], follow_redirects=False)
    assert response.status_code == 303
    url = response.headers["location"]
    assert client.get(url).status_code == 200
    assert client.get(url + ".csv").status_code == 200
    assert client.get(url + ".md").status_code == 200
    assert client.get("/app/me").status_code == 200
    assert client.get("/app/settings").status_code == 200


def test_bad_input_returns_form_error():
    client = TestClient(app)
    response = client.post("/app/run", data={f["name"]: "" for f in PRODUCT["fields"]})
    assert response.status_code == 400
    assert "alert" in response.text


def test_settings_save_redirects_and_persists_after_refresh():
    client = TestClient(app)
    response = client.post(
        "/app/settings",
        data={"display_name": "小米", "unit": "张"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/app/settings?saved=1"

    saved = client.get("/app/settings?saved=1")
    assert saved.status_code == 200
    assert "设置已保存" in saved.text
    assert 'value="小米"' in saved.text
    assert 'value="张"' in saved.text

    refreshed = client.get("/app/settings")
    assert refreshed.status_code == 200
    assert "设置已保存" not in refreshed.text
    assert 'value="小米"' in refreshed.text
    assert 'value="张"' in refreshed.text
