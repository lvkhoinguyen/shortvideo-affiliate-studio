from __future__ import annotations

import io
import subprocess
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.core.search_store import SearchCollectionStore
from app.main import app
from app.models.dubbing import TranscriptSegment
from app.models.search import PlatformStatus, SearchRequest, SearchResponse, UnifiedVideoItem
from app.services import batch_runner
from app.services.stage2_dubbing import asr_diarizer, language_resolver, translator, tts_sync
from app.services.stage5_variants import variant_builder


def _create_vertical_mp4(path: Path, duration: float = 2.5) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=navy:s=540x960:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=220:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return path


def _fake_mp3_bytes(ffmpeg: str, tmp_dir: Path) -> bytes:
    wav = tmp_dir / "_fake_tts.wav"
    mp3 = tmp_dir / "_fake_tts.mp3"
    sr = 22050
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    sf.write(str(wav), 0.25 * np.sin(2 * np.pi * 440 * t), sr)
    subprocess.run([ffmpeg, "-y", "-i", str(wav), str(mp3)], capture_output=True, check=True)
    return mp3.read_bytes()


def test_bulk_review_and_batch_pipeline(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    items = [
        UnifiedVideoItem(
            id="vid_1",
            platform="youtube",
            title="Serum Video 1",
            url="https://youtube.com/shorts/vid_1",
            duration=2.5,
            duration_formatted="00:02",
            width=540,
            height=960,
            is_vertical=True,
        ),
        UnifiedVideoItem(
            id="vid_2",
            platform="youtube",
            title="Serum Video 2 (Fail Download)",
            url="https://youtube.com/shorts/vid_2",
            duration=2.5,
            duration_formatted="00:02",
            width=540,
            height=960,
            is_vertical=True,
        ),
        UnifiedVideoItem(
            id="vid_3",
            platform="youtube",
            title="Serum Video 3",
            url="https://youtube.com/shorts/vid_3",
            duration=2.5,
            duration_formatted="00:02",
            width=540,
            height=960,
            is_vertical=True,
        ),
    ]

    store = SearchCollectionStore()
    col = store.create_or_append_from_search(
        SearchRequest(query="serum", platforms=["youtube"], save_collection=True),
        SearchResponse(
            query="serum",
            total=len(items),
            items=items,
            platform_status={"youtube": PlatformStatus(ok=True, count=3, mode="test")},
        ),
    )
    cid = col.collection_id

    with TestClient(app) as client:
        # 1. Bulk review subset
        r_sub = client.post(
            f"/api/search/collections/{cid}/bulk-review",
            json={
                "review_status": "approved",
                "items": [{"platform": "youtube", "id": "vid_1"}],
            },
        )
        assert r_sub.status_code == 200, r_sub.text
        statuses = {e["item"]["id"]: e["review_status"] for e in r_sub.json()["items"]}
        assert statuses == {"vid_1": "approved", "vid_2": "pending", "vid_3": "pending"}

        # 2. Bulk review all
        r_all = client.post(
            f"/api/search/collections/{cid}/bulk-review",
            json={"review_status": "approved"},
        )
        assert r_all.status_code == 200
        assert all(e["review_status"] == "approved" for e in r_all.json()["items"])

        # Reset back to pending before testing batch auto-approval
        client.post(f"/api/search/collections/{cid}/bulk-review", json={"review_status": "pending"})

        # Mock download & Stage 2/3/5 external dependencies
        from app.services.stage1_search import aggregator

        async def fake_download(item: UnifiedVideoItem, dest_dir: Path) -> Path:
            if item.id == "vid_2":
                raise RuntimeError("Simulated download error")
            return _create_vertical_mp4(dest_dir / f"{item.id}.mp4", 2.5)

        monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download)

        monkeypatch.setattr(settings, "gemini_api_key", "")
        monkeypatch.setattr(settings, "groq_api_key", "")

        monkeypatch.setattr(
            asr_diarizer,
            "_run_faster_whisper",
            lambda wav: (
                "en",
                [TranscriptSegment(id=0, start=0.0, end=2.0, text="Best skincare serum")],
            ),
        )
        monkeypatch.setattr(
            translator,
            "_translate_with_google_free",
            lambda segs, tgt: [s.model_copy(update={"translated_text": "Serum dưỡng da tốt nhất"}) for s in segs],
        )

        async def fake_voices():
            return list(language_resolver._FALLBACK_VOICES)

        monkeypatch.setattr(language_resolver, "get_all_voices", fake_voices)
        monkeypatch.setattr(batch_runner, "get_all_voices", fake_voices)

        ffmpeg = resolve_ffmpeg_path()
        assert ffmpeg
        mp3_bytes = _fake_mp3_bytes(ffmpeg, tmp_path)

        async def fake_tts_sample(**kwargs) -> bytes:
            return mp3_bytes

        monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_tts_sample)

        # 3. Start full batch pipeline (vid_1 succeeds, vid_2 fails, vid_3 succeeds)
        start_resp = client.post(
            "/api/batch/start",
            json={
                "collection_id": cid,
                "items": [it.model_dump() for it in items],
                "approve_in_collection": True,
                "max_stage": 5,
                "target_language": "vi",
                "audio_mode": "mute_original",
                "auto_detect_masks": False,
                "variant_count": 2,
                "enable_visual_variations": False,
            },
        )
        assert start_resp.status_code == 200, start_resp.text
        batch_id = start_resp.json()["batch_id"]

        final_state = None
        deadline = time.time() + 60.0
        while time.time() < deadline:
            poll = client.get(f"/api/batch/{batch_id}")
            assert poll.status_code == 200
            final_state = poll.json()
            if final_state["status"] != "running":
                break
            time.sleep(0.2)

        assert final_state is not None
        assert final_state["status"] == "completed_with_errors", f"Batch state: {final_state}"
        assert final_state["completed_count"] == 2
        assert final_state["failed_count"] == 1

        by_id = {it["item_id"]: it for it in final_state["items"]}
        assert by_id["vid_1"]["status"] == "completed"
        assert by_id["vid_1"]["variants_count"] == 1
        assert by_id["vid_1"]["job_id"]
        assert by_id["vid_2"]["status"] == "failed"
        assert "Simulated download error" in (by_id["vid_2"]["error"] or "")
        assert by_id["vid_3"]["status"] == "completed"
        assert by_id["vid_3"]["variants_count"] == 1

        # Collection should now mark all targeted items approved and link job_id for completed items
        col_after = client.get(f"/api/search/collections/{cid}").json()
        entries_after = {e["item"]["id"]: e for e in col_after["items"]}
        assert entries_after["vid_1"]["review_status"] == "approved"
        assert entries_after["vid_1"]["job_id"] == by_id["vid_1"]["job_id"]
        assert entries_after["vid_3"]["job_id"] == by_id["vid_3"]["job_id"]


def test_google_free_translator_batches_and_retries(monkeypatch):
    import deep_translator

    calls: list[str] = []

    class FakeGoogleTranslator:
        def __init__(self, source="auto", target="vi"):
            self.source = source
            self.target = target

        def translate(self, text: str) -> str:
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError("Server Error: You made too many requests to the server.")
            return "\n".join(f"[VI] {line}" for line in text.splitlines())

    monkeypatch.setattr(deep_translator, "GoogleTranslator", FakeGoogleTranslator)
    monkeypatch.setattr(translator.time, "sleep", lambda _: None)

    segs = [
        TranscriptSegment(id=i, start=float(i), end=float(i + 1), text=f"Line {i}")
        for i in range(10)
    ]
    out = translator._translate_with_google_free(segs, "vi")
    assert len(out) == 10
    assert out[0].translated_text == "[VI] Line 0"
    assert out[9].translated_text == "[VI] Line 9"
    # 10 segments batched into 1 payload (retried once after rate-limit error = 2 calls total)
    assert len(calls) == 2


def test_extract_json_array_handles_proxy_broken_newlines():
    broken = (
        '[\n'
        '  {"id":\n 0, "translated\n_text": "Xin\n chào bạn"},\n'
        '  {"id": 1, "translated_text": "Sản phẩm\nrất tốt"}\n'
        ']'
    )
    rows = translator._extract_json_array(broken)
    assert len(rows) == 2
    assert rows[0]["id"] == 0
    assert rows[0]["translated_text"] == "Xin chào bạn"
    assert rows[1]["translated_text"] == "Sản phẩm rất tốt"


def test_google_translate_with_backoff_enforces_timeout():
    import pytest

    class HangingTranslator:
        def translate(self, text: str) -> str:
            time.sleep(2.0)
            return text

    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        translator._google_translate_with_backoff(HangingTranslator(), "hello", timeout_s=0.15)
    assert time.monotonic() - t0 < 1.2


def test_batch_cancel_transitions_promptly(tmp_path: Path, monkeypatch):
    import asyncio

    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    item = UnifiedVideoItem(
        id="slow_1",
        platform="youtube",
        title="Slow Video",
        url="https://youtube.com/shorts/slow_1",
        duration=3.0,
        duration_formatted="00:03",
        width=540,
        height=960,
        is_vertical=True,
    )
    from app.services.stage1_search import aggregator

    async def slow_download(*args, **kwargs):
        await asyncio.sleep(30.0)
        raise AssertionError("Should have been cancelled")

    monkeypatch.setattr(aggregator, "_download_raw_for_item", slow_download)

    with TestClient(app) as client:
        start_resp = client.post(
            "/api/batch/start",
            json={
                "items": [item.model_dump()],
                "approve_in_collection": False,
                "max_stage": 2,
            },
        )
        assert start_resp.status_code == 200
        batch_id = start_resp.json()["batch_id"]
        time.sleep(0.1)

        cancel_resp = client.post(f"/api/batch/{batch_id}/cancel")
        assert cancel_resp.status_code == 200

        state = None
        for _ in range(20):
            state = client.get(f"/api/batch/{batch_id}").json()
            if state["status"] == "cancelled":
                break
            time.sleep(0.05)

        assert state is not None
        assert state["status"] == "cancelled"
        assert state["items"][0]["status"] == "cancelled"


def test_export_standard_mp4_downscales_4k_and_stream_copies(tmp_path: Path):
    from app.core.media_export import export_standard_mp4

    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    raw_4k = tmp_path / "raw_4k.mp4"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=2160x3840:d=1.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:duration=1.0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(raw_4k),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    scaled = tmp_path / "scaled.mp4"
    meta_scaled = export_standard_mp4(raw_4k, scaled)
    assert max(meta_scaled.width, meta_scaled.height) <= 1920
    assert meta_scaled.width == 1080
    assert meta_scaled.height == 1920
    assert meta_scaled.video_codec == "h264"
    assert meta_scaled.audio_codec == "aac"
    assert meta_scaled.pix_fmt == "yuv420p"
    assert meta_scaled.has_faststart is True

    copied = tmp_path / "copied.mp4"
    meta_copied = export_standard_mp4(scaled, copied, copy_video_if_compatible=True)
    assert meta_copied.width == 1080
    assert meta_copied.height == 1920
    assert meta_copied.video_codec == "h264"
    assert meta_copied.audio_codec == "aac"
    assert meta_copied.pix_fmt == "yuv420p"
    assert meta_copied.has_faststart is True
