from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.core.job_store import JobStore
from app.main import app
from app.services import tiktok_publisher


def _seed_job_with_variant(tmp_path: Path) -> tuple[str, str, Path]:
    store = JobStore()
    job = store.create_job(
        source_item={
            "id": "tt_src_1",
            "platform": "youtube",
            "title": "Test video TikTok",
            "url": "https://www.youtube.com/shorts/tt_src_1",
        }
    )
    job_dir = store.get_job_dir(job.job_id)
    variants_dir = job_dir / "variants"
    variants_dir.mkdir(parents=True, exist_ok=True)
    vfile = variants_dir / "variant_01.mp4"
    vfile.write_bytes(b"\x00\x00\x00 ftypisom" + b"0" * 2048)
    (variants_dir / "manifest.json").write_text(
        json.dumps(
            {
                "variants": [
                    {
                        "variant_id": "v01",
                        "filename": "variant_01.mp4",
                        "title": "Biến thể test đăng TikTok",
                        "tiktok_caption": "Caption test #tiktok",
                        "tiktok_hashtags": ["#tiktok", "#test"],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return job.job_id, "variants/variant_01.mp4", vfile


def _reset_publisher_state(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    tiktok_publisher._publish_tasks.clear()
    tiktok_publisher._active_publish_id = None
    tiktok_publisher._login_in_progress = False
    tiktok_publisher._login_message = ""


def test_tiktok_status_and_preflight(monkeypatch, tmp_path: Path):
    _reset_publisher_state(monkeypatch, tmp_path)
    job_id, rel_path, _ = _seed_job_with_variant(tmp_path)

    with TestClient(app) as client:
        r_status = client.get("/api/tiktok/status")
        assert r_status.status_code == 200
        body = r_status.json()
        assert body["connected"] is False
        assert "playwright_available" in body
        assert "chromium_installed" in body
        assert "profile_path" in body

        r_pre = client.get(
            "/api/tiktok/preflight",
            params={"job_id": job_id, "relative_path": rel_path},
        )
        assert r_pre.status_code == 200
        pre = r_pre.json()
        assert pre["size_bytes"] > 0
        assert isinstance(pre["warnings"], list)
        assert isinstance(pre["errors"], list)

        r_missing = client.get(
            "/api/tiktok/preflight",
            params={"job_id": job_id, "relative_path": "variants/does_not_exist.mp4"},
        )
        assert r_missing.status_code == 404


def test_tiktok_publish_persists_history_and_marks_output_library(monkeypatch, tmp_path: Path):
    _reset_publisher_state(monkeypatch, tmp_path)
    job_id, rel_path, _ = _seed_job_with_variant(tmp_path)

    def fake_worker(publish_id: str, req, raw_file_path: Path) -> None:
        now = tiktok_publisher._now_iso()
        tiktok_publisher._update_task(
            publish_id,
            status="published",
            detail="Đã đăng video lên TikTok thành công (mock)!",
            published_at=now,
        )
        tiktok_publisher._active_publish_id = None

    monkeypatch.setattr(tiktok_publisher, "_publish_worker", fake_worker)

    with TestClient(app) as client:
        r_pub = client.post(
            "/api/tiktok/publish",
            json={
                "job_id": job_id,
                "relative_path": rel_path,
                "caption": "Video test đăng TikTok #xuhuong",
                "privacy": "public",
                "mode": "prefill_review",
            },
        )
        assert r_pub.status_code == 200
        pub_id = r_pub.json()["publish_id"]

        # Wait briefly for mocked daemon thread
        deadline = time.time() + 3.0
        final_task = None
        while time.time() < deadline:
            r_poll = client.get(f"/api/tiktok/publish/{pub_id}")
            assert r_poll.status_code == 200
            final_task = r_poll.json()
            if final_task["status"] == "published":
                break
            time.sleep(0.05)

        assert final_task is not None
        assert final_task["status"] == "published"
        assert final_task["published_at"] is not None

        r_out = client.get("/api/jobs/outputs")
        assert r_out.status_code == 200
        items = r_out.json()["items"]
        hit = next(it for it in items if it["job_id"] == job_id and it["relative_path"] == rel_path)
        assert hit["published_to_tiktok"] is True
        assert hit["last_published_at"] == final_task["published_at"]

        r_status = client.get("/api/tiktok/status")
        assert r_status.status_code == 200
        assert any(t["publish_id"] == pub_id for t in r_status.json()["recent_publishes"])


def test_tiktok_open_studio_and_logout(monkeypatch, tmp_path: Path):
    _reset_publisher_state(monkeypatch, tmp_path)
    job_id, rel_path, vfile = _seed_job_with_variant(tmp_path)

    # Mark connected in state file first
    state = tiktok_publisher._default_state()
    state["connected"] = True
    state["account_name"] = "@demo_channel"
    tiktok_publisher._save_state(state)

    opened_urls: list[str] = []
    popens: list[list[str]] = []

    monkeypatch.setattr(tiktok_publisher.webbrowser, "open", lambda url: (opened_urls.append(url), True)[1])
    monkeypatch.setattr(tiktok_publisher.subprocess, "Popen", lambda args, **kwargs: popens.append(args))

    with TestClient(app) as client:
        r_open = client.post(
            "/api/tiktok/open-studio",
            json={"job_id": job_id, "relative_path": rel_path},
        )
        assert r_open.status_code == 200
        body = r_open.json()
        assert body["opened_browser"] is True
        assert body["opened_folder"] is True
        assert Path(body["file_path"]).resolve() == vfile.resolve()
        assert body["studio_url"] == tiktok_publisher.TIKTOK_STUDIO_UPLOAD_URL
        assert opened_urls == [tiktok_publisher.TIKTOK_STUDIO_UPLOAD_URL]
        assert len(popens) == 1

        r_logout = client.post("/api/tiktok/logout")
        assert r_logout.status_code == 200
        lo = r_logout.json()
        assert lo["connected"] is False
        assert lo["account_name"] == ""
