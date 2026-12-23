#!/usr/bin/env python
"""Executable live E2E API test suite (TC-01 to TC-14) against a running ShortVideo 9:16 server."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import httpx

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
FFMPEG_PATH = WORKSPACE_ROOT / "bin" / "ffmpeg.exe"
FFPROBE_PATH = WORKSPACE_ROOT / "bin" / "ffprobe.exe"
DATA_JOBS_DIR = WORKSPACE_ROOT / "data" / "jobs"


@dataclass
class TestCaseResult:
    id: str
    name: str
    status: str  # PASS | FAIL
    duration_ms: float
    detail: str = ""


def _make_synthetic_vertical_mp4(output_path: Path, duration: float = 2.5) -> Path:
    ffmpeg = str(FFMPEG_PATH) if FFMPEG_PATH.is_file() else "ffmpeg"
    # Multi-color gradient / scene switch so PySceneDetect also sees clear content
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1e293b:s=360x640:d={duration / 2:.2f}:r=25",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x7c2d12:s=360x640:d={duration / 2:.2f}:r=25",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=440:d={duration:.2f}",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
        "-map",
        "[vout]",
        "-map",
        "2:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        "-shortest",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not output_path.exists():
        raise RuntimeError(f"FFmpeg synthetic clip creation failed: {proc.stderr[-400:]}")
    return output_path


def _seed_stage2_artifacts(job_dir: Path) -> None:
    """Seed realistic ASR + Vietnamese translation + dub_config so UI & Stage 3 can test live."""
    speakers = [
        {
            "speaker_id": "SPEAKER_00",
            "label": "Người nói 1 (Nữ)",
            "gender": "female",
            "median_f0_hz": 215.0,
            "gender_confidence": 0.92,
            "voice_id": "edge-style:vi-VN-HoaiMyNeural:energetic",
            "rate": "+0%",
            "pitch": "+0Hz",
            "segment_count": 2,
        }
    ]
    segments = [
        {
            "id": 0,
            "start": 0.1,
            "end": 1.25,
            "speaker_id": "SPEAKER_00",
            "text": "This miracle serum cures skin problems, 100% guaranteed!",
            "translated_text": "Serum này chữa khỏi mọi vấn đề da 100% đảm bảo kỳ diệu!",
        },
        {
            "id": 1,
            "start": 1.3,
            "end": 2.4,
            "speaker_id": "SPEAKER_00",
            "text": "Only 99K today, fast shipping nationwide.",
            "translated_text": "Hôm nay giá chỉ 99K, giao hàng nhanh toàn quốc!",
        },
    ]
    asr_payload = {
        "job_id": job_dir.name,
        "source_language": "en",
        "asr_engine": "live_test_seed",
        "diarization_engine": "single",
        "duration": 2.5,
        "speakers": speakers,
        "segments": segments,
        "asr_hash": "live_test_seed_hash",
        "cached": False,
    }
    (job_dir / "asr.json").write_text(json.dumps(asr_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    trans_dir = job_dir / "translations"
    trans_dir.mkdir(parents=True, exist_ok=True)
    trans_payload = {
        "target_language": "vi",
        "translator_engine": "live_test_seed",
        "speakers": speakers,
        "segments": segments,
    }
    (trans_dir / "vi.json").write_text(json.dumps(trans_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    dub_cfg = {
        "target_language": "vi",
        "audio_mode": "mute_original",
        "bgm_volume": 0.3,
        "bgm_ducking": True,
        "speakers": speakers,
        "segments": segments,
    }
    (job_dir / "dub_config.json").write_text(json.dumps(dub_cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def run_suite(base_url: str, keep_job: bool) -> int:
    results: list[TestCaseResult] = []
    ctx: dict[str, object] = {}

    def execute(tc_id: str, name: str, fn: Callable[[], str]) -> None:
        t0 = time.perf_counter()
        try:
            detail = fn() or "OK"
            dt = (time.perf_counter() - t0) * 1000.0
            results.append(TestCaseResult(tc_id, name, "PASS", round(dt, 1), detail))
            print(f"[PASS] {tc_id} | {name} ({dt:.0f}ms) — {detail}")
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000.0
            results.append(TestCaseResult(tc_id, name, "FAIL", round(dt, 1), str(exc)))
            print(f"[FAIL] {tc_id} | {name} ({dt:.0f}ms) — {exc}")

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=60.0) as client, tempfile.TemporaryDirectory() as td:
        tmp_mp4 = _make_synthetic_vertical_mp4(Path(td) / "live_sample_9_16.mp4", duration=2.5)

        def tc01() -> str:
            r = client.get("/api/health")
            assert r.status_code == 200, f"HTTP {r.status_code}"
            d = r.json()
            assert d.get("status") == "ok", d
            assert d.get("ffmpeg_ok") is True, d
            assert d.get("ffprobe_ok") is True, d
            return f"ffmpeg_ok=True, ffprobe_ok=True, gemini={d.get('gemini_configured')}"

        def tc02() -> str:
            r = client.get("/")
            assert r.status_code == 200, f"HTTP {r.status_code}"
            assert '<div id="root">' in r.text, "Missing SPA #root container"
            return f"HTML {len(r.text)} bytes served cleanly"

        def tc03() -> str:
            with tmp_mp4.open("rb") as f:
                r = client.post(
                    "/api/search/upload-video",
                    files={"file": ("live_sample_9_16.mp4", f, "video/mp4")},
                    data={"auto_crop_to_9_16": "true"},
                )
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text[:300]}"
            d = r.json()
            job = d["job"]
            meta = job["probe_meta"]
            assert meta["is_vertical_9_16"] is True, meta
            ctx["job_id"] = job["job_id"]
            ctx["job_dir"] = DATA_JOBS_DIR / job["job_id"]
            return f"job_id={job['job_id']} ({meta['width']}x{meta['height']}, {meta['duration']}s)"

        def tc04() -> str:
            r = client.get("/api/dubbing/languages")
            assert r.status_code == 200, f"HTTP {r.status_code}"
            voices = r.json().get("voices") or []
            styles = [v for v in voices if v.get("provider") == "edge_style"]
            ids = {v["short_name"] for v in styles}
            assert len(styles) >= 8, f"Expected >=8 edge_style voices, got {len(styles)}"
            assert "edge-style:vi-VN-HoaiMyNeural:energetic" in ids
            assert "edge-style:vi-VN-NamMinhNeural:news" in ids
            return f"{len(styles)} edge_style presets available (total {len(voices)} voices)"

        def tc05() -> str:
            jid = str(ctx["job_id"])
            payload = {
                "segments": [
                    {
                        "id": 1,
                        "start": 0.0,
                        "end": 1.5,
                        "text": "Sản phẩm này chữa khỏi bệnh 100% đảm bảo kỳ diệu, số 1 thế giới!",
                    },
                    {
                        "id": 2,
                        "start": 1.5,
                        "end": 3.0,
                        "text": "Miracle magic pill cures acne, no side effects!",
                    },
                ],
                "auto_clean": False,
                "use_llm": False,
            }
            r = client.post(f"/api/dubbing/{jid}/validate-claims", json=payload)
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text}"
            d = r.json()
            assert d["is_clean"] is False, d
            vs = d["violations"]
            assert any(v["severity"] == "block" for v in vs), vs
            assert any(v["severity"] == "warn" for v in vs), vs
            assert not any("khỏi khỏi" in v["matched"].lower() or "đảm bảo đảm bảo" in v["matched"].lower() for v in vs), vs
            return f"Detected {len(vs)} violations cleanly (no duplicate capture bug)"

        def tc06() -> str:
            jid = str(ctx["job_id"])
            payload = {
                "segments": [
                    {
                        "id": 1,
                        "start": 0.0,
                        "end": 1.5,
                        "text": "Sản phẩm này chữa khỏi bệnh 100% đảm bảo kỳ diệu!",
                    }
                ],
                "auto_clean": True,
                "use_llm": False,
            }
            r = client.post(f"/api/dubbing/{jid}/validate-claims", json=payload)
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text}"
            d = r.json()
            assert d["is_clean"] is True, d
            assert d["rewrite_engine"] == "rule_based", d
            cleaned_txt = d["cleaned_segments"][0]["text"]
            return f"Rewritten safely via rule_based: '{cleaned_txt}'"

        def tc07() -> str:
            jid = str(ctx["job_id"])
            r = client.post(f"/api/jobs/{jid}/skip-stage", json={"stage": "stage2"})
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text}"
            d = r.json()
            assert d["current_stage"] == "stage2_done", d
            assert d["status"] == "dubbed_skipped", d
            return f"status={d['status']}, stage={d['current_stage']}"

        def tc08() -> str:
            jid = str(ctx["job_id"])
            job_dir = Path(ctx["job_dir"])  # type: ignore[arg-type]
            _seed_stage2_artifacts(job_dir)
            r_det = client.post(f"/api/masking/{jid}/detect", json={"force_redetect": True, "sample_fps": 1.0})
            assert r_det.status_code == 200, f"detect HTTP {r_det.status_code}: {r_det.text[:250]}"
            r_st = client.get(f"/api/masking/{jid}/state")
            assert r_st.status_code == 200, f"state HTTP {r_st.status_code}"
            st = r_st.json()
            assert st["has_subtitles"] is True, st
            assert "vi" in st["available_subtitle_languages"], st
            return f"has_subtitles=True, langs={st['available_subtitle_languages']}, frames={r_det.json()['frames_scanned']}"

        def tc09() -> str:
            jid = str(ctx["job_id"])
            payload = {
                "regions": [
                    {
                        "id": "live_r1",
                        "kind": "hardsub",
                        "label": "Old sub",
                        "x": 20,
                        "y": 510,
                        "w": 320,
                        "h": 75,
                        "method": "boxblur",
                        "blur_strength": 10,
                        "enabled": True,
                    }
                ],
                "use_stage2_audio": False,
                "subtitle": {
                    "enabled": True,
                    "style": "karaoke_highlight",
                    "position": "bottom",
                    "target_language": "vi",
                    "font_scale": 1.0,
                },
                "overlay": {
                    "watermark_text": "@LiveDemo: VN",
                    "watermark_position": "top_right",
                    "price_badge_text": "Chỉ 99K - 50% OFF",
                    "price_badge_position": "top_left",
                    "social_proof_text": "4.9/5 | Đã bán 12,000+",
                    "social_proof_position": "top_center",
                },
            }
            r = client.post(f"/api/masking/{jid}/render", json=payload)
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text[:400]}"
            d = r.json()
            assert d["regions_applied"] == 1, d
            assert d["subtitle_burned"] is True, d
            assert d["overlays_applied"] == 3, d
            pm = d["probe_meta"]
            assert pm["video_codec"] == "h264" and pm["pix_fmt"] == "yuv420p" and pm["audio_codec"] == "aac", pm
            assert pm["is_vertical_9_16"] is True, pm
            return f"h264/yuv420p/aac, sub=karaoke_highlight, overlays=3, {pm['size_bytes']} bytes"

        def tc10() -> str:
            jid = str(ctx["job_id"])
            presets = ["classic_box", "outline_bold", "science_yellow", "minimal_clean"]
            for style in presets:
                r = client.post(
                    f"/api/masking/{jid}/render",
                    json={
                        "regions": [],
                        "use_stage2_audio": False,
                        "subtitle": {
                            "enabled": True,
                            "style": style,
                            "position": "bottom",
                            "target_language": "vi",
                            "font_scale": 1.0,
                        },
                    },
                )
                assert r.status_code == 200, f"style={style} HTTP {r.status_code}: {r.text[:250]}"
                assert r.json()["subtitle_burned"] is True, f"style={style} subtitle_burned False"
            return f"All 4 presets rendered cleanly: {', '.join(presets)}"

        def tc11() -> str:
            jid = str(ctx["job_id"])
            r = client.get(f"/api/jobs/{jid}/media/master.mp4", headers={"Range": "bytes=0-1023"})
            assert r.status_code == 206, f"Expected 206, got {r.status_code}"
            assert len(r.content) == 1024, f"Expected 1024 bytes, got {len(r.content)}"
            cr = r.headers.get("content-range", "")
            assert cr.startswith("bytes 0-1023/"), f"Bad Content-Range: {cr}"
            return f"HTTP 206 ({cr})"

        def tc12() -> str:
            jid = str(ctx["job_id"])
            r = client.post(f"/api/jobs/{jid}/skip-stage", json={"stage": "stage3"})
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text}"
            d = r.json()
            assert d["current_stage"] == "stage3_done", d
            assert d["status"] == "master_ready", d
            r_chk = client.get(f"/api/jobs/{jid}/media/master.mp4", headers={"Range": "bytes=0-63"})
            assert r_chk.status_code == 206, f"Skipped master.mp4 not streamable: {r_chk.status_code}"
            return f"status={d['status']}, master.mp4 recreated & streamable"

        def tc13() -> str:
            jid = str(ctx["job_id"])
            r = client.post(f"/api/opencut/{jid}/finalize", json={"source": "master"})
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text}"
            d = r.json()
            assert d["stage5_input"] == "master.mp4", d
            return f"stage5_input={d['stage5_input']}, stage={d['job']['current_stage']}"

        def tc14() -> str:
            jid = str(ctx["job_id"])
            r = client.post(f"/api/variants/{jid}/detect-scenes", json={"force_redetect": True})
            assert r.status_code == 200, f"HTTP {r.status_code}: {r.text[:250]}"
            d = r.json()
            scenes = d.get("scenes") or []
            assert len(scenes) >= 1, d
            return f"{len(scenes)} scene(s) detected via {d.get('detector_engine', 'pyscenedetect')}"

        execute("TC-01", "Health endpoint & FFmpeg/FFprobe readiness", tc01)
        execute("TC-02", "SPA frontend served at root (/)", tc02)
        execute("TC-03", "Upload local 9:16 video & create job", tc03)
        if "job_id" in ctx:
            execute("TC-04", "Stage 2 Edge-TTS expressive presets catalog", tc04)
            execute("TC-05", "Claim Validator detects VI/EN banned claims cleanly", tc05)
            execute("TC-06", "Claim Validator auto-cleans safely (rule_based)", tc06)
            execute("TC-07", "Skip Stage 2 endpoint transitions to stage2_done", tc07)
            execute("TC-08", "Stage 3 state & OCR detect with seeded subtitles", tc08)
            execute("TC-09", "Stage 3 render: mask + karaoke hardsub + 3 overlays", tc09)
            execute("TC-10", "Stage 3 render: remaining 4 ASS subtitle presets", tc10)
            execute("TC-11", "HTTP 206 Range streaming for master.mp4", tc11)
            execute("TC-12", "Skip Stage 3 endpoint outputs valid master.mp4", tc12)
            execute("TC-13", "Stage 4 finalize transitions to Stage 5 input", tc13)
            execute("TC-14", "Stage 5 PySceneDetect detects scenes on master.mp4", tc14)

            if keep_job:
                print(f"\nLIVE_TEST_JOB_ID={ctx['job_id']}")
            else:
                client.delete(f"/api/jobs/{ctx['job_id']}")
                print(f"\nCleaned up test job: {ctx['job_id']}")

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    print(f"\n=== SUMMARY: {passed}/{len(results)} PASSED, {failed} FAILED ===")
    print("JSON_REPORT=" + json.dumps([asdict(r) for r in results], ensure_ascii=False))
    return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--keep-job", action="store_true", help="Keep created test job for browser UI verification")
    args = parser.parse_args()
    return run_suite(args.base_url, args.keep_job)


if __name__ == "__main__":
    raise SystemExit(main())
