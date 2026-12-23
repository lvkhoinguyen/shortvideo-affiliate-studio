from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.core.job_store import JobStore
from app.main import app


def test_output_library_lists_variants_master_dubbed_and_supports_download(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    store = JobStore()
    job = store.create_job(
        source_item={
            "id": "src_1",
            "platform": "youtube",
            "title": "Nông sản sạch Đà Lạt",
            "url": "https://www.youtube.com/shorts/src_1",
        }
    )
    job_dir = store.get_job_dir(job.job_id)
    (job_dir / "source_probe.json").write_text(
        json.dumps({"width": 1080, "height": 1920, "duration": 22.5}),
        encoding="utf-8",
    )

    fake_mp4 = b"\x00\x00\x00 ftypisom" + b"0" * 1024
    (job_dir / "dubbed.mp4").write_bytes(fake_mp4)
    (job_dir / "master.mp4").write_bytes(fake_mp4 + b"1" * 512)

    variants_dir = job_dir / "variants"
    variants_dir.mkdir(parents=True, exist_ok=True)
    (variants_dir / "variant_01.mp4").write_bytes(fake_mp4 + b"2" * 2048)
    (variants_dir / "variant_02.mp4").write_bytes(fake_mp4 + b"3" * 2048)
    (variants_dir / "manifest.json").write_text(
        json.dumps(
            {
                "variants": [
                    {
                        "variant_id": "v01",
                        "filename": "variant_01.mp4",
                        "title": "Hook mạnh nông sản",
                        "strategy": "growth_follow",
                        "visual_preset": "warm_fresh",
                        "originality_score": 100,
                        "tiktok_caption": "Rau sạch Đà Lạt siêu tươi!",
                        "tiktok_hashtags": ["#nongsansach", "#dalat"],
                        "probe_meta": {"width": 1080, "height": 1920, "duration": 21.0},
                        "created_at": "2026-12-20T12:00:00+00:00",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Seed a saved search collection linking the job to topic "nông sản"
    lists_dir = tmp_path / "search_lists"
    lists_dir.mkdir(parents=True, exist_ok=True)
    (lists_dir / "list_test_nongsan.json").write_text(
        json.dumps(
            {
                "collection_id": "list_test_nongsan",
                "topic": "nông sản",
                "items": [
                    {
                        "item": {"id": "src_1", "platform": "youtube", "title": "Nông sản sạch Đà Lạt"},
                        "job_id": job.job_id,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    with TestClient(app) as client:
        # Must NOT collide with GET /api/jobs/{job_id}
        resp = client.get("/api/jobs/outputs")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 4
        assert body["variant_count"] == 2
        assert body["master_count"] == 1
        assert body["dubbed_count"] == 1
        assert len(body["topics"]) == 1
        assert body["topics"][0]["topic"] == "nông sản"
        assert body["topics"][0]["count"] == 4
        assert body["topics"][0]["variant_count"] == 2

        items = body["items"]
        assert [it["kind"] for it in items] == ["variant", "variant", "master", "dubbed"]
        assert [it["is_final_output"] for it in items] == [True, True, False, False]
        assert all(it["source_key"] == "youtube:src_1" for it in items)
        v1 = items[0]
        assert v1["filename"] == "variant_01.mp4"
        assert v1["title"] == "Hook mạnh nông sản"
        assert v1["topic"] == "nông sản"
        assert v1["collection_id"] == "list_test_nongsan"
        assert v1["thumbnail_url"] == f"/api/jobs/{job.job_id}/thumb/variants/variant_01.mp4"
        assert v1["originality_score"] == 100
        assert v1["tiktok_caption"] == "Rau sạch Đà Lạt siêu tươi!"
        assert v1["tiktok_hashtags"] == ["#nongsansach", "#dalat"]
        assert v1["download_zip_url"] == f"/api/variants/{job.job_id}/download-all.zip"

        # HEAD request returns 200 with Accept-Ranges and Content-Length
        r_head = client.head(v1["video_url"])
        assert r_head.status_code == 200
        assert r_head.headers.get("accept-ranges") == "bytes"
        assert int(r_head.headers.get("content-length", "0")) > 0

        # Range streaming without ?download=1 returns 206 inline
        r_stream = client.get(v1["video_url"], headers={"Range": "bytes=0-15"})
        assert r_stream.status_code == 206
        assert "content-disposition" not in r_stream.headers
        assert len(r_stream.content) == 16

        # ?download=1 returns Content-Disposition: attachment
        r_dl = client.get(v1["download_url"])
        assert r_dl.status_code == 200
        assert 'attachment; filename="variant_01.mp4"' in r_dl.headers.get("content-disposition", "")

        # Existing single-job detail route still works
        r_job = client.get(f"/api/jobs/{job.job_id}")
        assert r_job.status_code == 200
        assert r_job.json()["job_id"] == job.job_id
