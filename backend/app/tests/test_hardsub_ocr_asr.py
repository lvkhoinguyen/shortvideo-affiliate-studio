from __future__ import annotations

from pathlib import Path

from app.core.job_store import JobStore
from app.models.dubbing import TranscriptSegment
from app.models.media import VideoMeta
from app.services.stage2_dubbing import asr_diarizer
from app.services.stage2_dubbing.hardsub_ocr import (
    detect_caption_language,
    merge_ocr_caption_timeline,
)


def test_detect_caption_language():
    assert detect_caption_language(["前段时间有宝子问", "一个是氨基酸洁面乳"]) == "zh"
    assert detect_caption_language(["これはテストです"]) == "ja"
    assert detect_caption_language(["안녕하세요 피부 관리"]) == "ko"
    assert detect_caption_language(["Rửa mặt sạch mỗi ngày nhé"]) == "vi"
    assert detect_caption_language(["Apply serum morning and night"]) == "en"


def test_merge_ocr_caption_timeline_merges_typos_and_is_monotonic():
    raw = [
        (0.5, "前段时间有宝子问", 0.96),
        (1.0, "前段时间有宝子间", 0.80),  # 1-char OCR typo, lower conf
        (1.5, "给你们看一下护肤品", 0.95),
        (2.0, "给你们看一下护肤品", 0.97),
        (3.5, "一个是氨基酸洁面乳", 0.94),
    ]
    segs = merge_ocr_caption_timeline(raw, duration=5.0, step_sec=0.5)
    assert len(segs) == 3
    assert segs[0].text == "前段时间有宝子问"
    assert segs[1].text == "给你们看一下护肤品"
    assert segs[2].text == "一个是氨基酸洁面乳"
    for i in range(1, len(segs)):
        assert segs[i].start >= segs[i - 1].end
        assert segs[i].end > segs[i].start


def test_analyze_prefers_hardsub_ocr_on_bilibili_and_falls_back_to_whisper(monkeypatch, tmp_path: Path):
    store = JobStore(jobs_root=tmp_path / "jobs")
    job = store.create_job(
        job_id="job_bili_ocr",
        source_item={"platform": "bilibili", "id": "BV1TEST", "title": "男程序员的护肤品推荐"},
    )
    job_dir = store.get_job_dir(job.job_id)
    (job_dir / "source.mp4").write_bytes(b"fake")
    job.probe_meta = VideoMeta(
        width=720,
        height=1280,
        duration=12.0,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
        pix_fmt="yuv420p",
        size_bytes=4,
        aspect_ratio=1.778,
        is_vertical_9_16=True,
        is_short=True,
        has_faststart=True,
    )
    store.save_job(job)

    import numpy as np
    import soundfile as sf

    def fake_extract(_src: Path, out: Path) -> Path:
        sf.write(str(out), np.zeros(16000 * 4, dtype=np.float32), 16000)
        return out

    monkeypatch.setattr(asr_diarizer, "extract_mono_audio_16k", fake_extract)
    monkeypatch.setattr(
        "app.services.stage2_dubbing.hardsub_ocr.extract_hardsub_ocr_transcript",
        lambda _mp4, _dur: (
            "zh",
            [
                TranscriptSegment(id=0, start=0.5, end=3.0, text="前段时间有宝子问"),
                TranscriptSegment(id=1, start=3.1, end=6.0, text="给你们看一下我每天用的护肤品"),
                TranscriptSegment(id=2, start=6.1, end=9.0, text="一个是氨基酸洁面乳"),
                TranscriptSegment(id=3, start=9.1, end=11.5, text="洗完不紧绷"),
            ],
        ),
    )

    def should_not_call_whisper(_wav: Path):
        raise AssertionError("Whisper should not be called when hardsub OCR succeeds on Bilibili")

    monkeypatch.setattr(asr_diarizer, "_run_faster_whisper", should_not_call_whisper)

    res = asr_diarizer.analyze_job_asr_and_speakers(job, job_dir, force_reanalyze=True)
    assert res.asr_engine == "hardsub_ocr"
    assert res.source_language == "zh"
    assert len(res.segments) == 4

    # Fallback case: OCR returns None -> must call Whisper
    called = {"whisper": False}

    def fake_whisper(_wav: Path):
        called["whisper"] = True
        return "zh", [TranscriptSegment(id=0, start=0.0, end=2.0, text="你好")]

    monkeypatch.setattr(
        "app.services.stage2_dubbing.hardsub_ocr.extract_hardsub_ocr_transcript",
        lambda _mp4, _dur: None,
    )
    monkeypatch.setattr(asr_diarizer, "_run_faster_whisper", fake_whisper)
    res2 = asr_diarizer.analyze_job_asr_and_speakers(job, job_dir, force_reanalyze=True)
    assert called["whisper"] is True
    assert res2.asr_engine == "faster_whisper"
