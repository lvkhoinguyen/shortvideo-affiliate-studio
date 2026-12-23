from __future__ import annotations

import subprocess
from pathlib import Path

from app.config import resolve_ffmpeg_path
from app.core.media_export import export_standard_mp4, probe_video, validate_short_vertical


def _gen_synthetic_video(out_path: Path, width: int, height: int, duration: float, rotate: int | None = None) -> None:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg, "ffmpeg must be available in bin/ or PATH for media tests"
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=blue:s={width}x{height}:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
    ]
    if rotate is not None:
        cmd.extend(["-metadata:s:v:0", f"rotate={rotate}"])
    cmd.append(str(out_path))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_export_standard_mp4_and_probe_vertical(tmp_path: Path):
    raw_vertical = tmp_path / "raw_vertical.mp4"
    _gen_synthetic_video(raw_vertical, 720, 1280, 2.0)

    out_mp4 = tmp_path / "source.mp4"
    meta = export_standard_mp4(raw_vertical, out_mp4)

    assert out_mp4.exists()
    assert meta.width == 720
    assert meta.height == 1280
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.pix_fmt == "yuv420p"
    assert meta.has_faststart is True
    assert meta.is_vertical_9_16 is True
    assert meta.is_short is True

    ok, err = validate_short_vertical(meta)
    assert ok is True
    assert err is None


def test_validate_rejects_horizontal_and_too_long(tmp_path: Path, monkeypatch):
    raw_horiz = tmp_path / "raw_horiz.mp4"
    _gen_synthetic_video(raw_horiz, 1280, 720, 2.0)
    horiz_meta = probe_video(raw_horiz)

    ok, err = validate_short_vertical(horiz_meta)
    assert ok is False
    assert err is not None

    # Test rotated 1280x720 video with Display Matrix rotation=-90 metadata -> treated as vertical 720x1280
    import json as _json
    from app.core import media_export

    orig_run = media_export.subprocess.run

    def fake_run_with_rotation(cmd, *args, **kwargs):
        res = orig_run(cmd, *args, **kwargs)
        payload = _json.loads(res.stdout)
        payload["streams"][0]["side_data_list"] = [{"side_data_type": "Display Matrix", "rotation": -90}]
        res.stdout = _json.dumps(payload)
        return res

    monkeypatch.setattr(media_export.subprocess, "run", fake_run_with_rotation)
    rot_meta = probe_video(raw_horiz)
    assert rot_meta.width == 720
    assert rot_meta.height == 1280
    ok_rot, _ = validate_short_vertical(rot_meta)
    assert ok_rot is True

    # Reject duration > 60.5s
    long_meta = rot_meta.model_copy(update={"duration": 62.0})
    ok_long, err_long = validate_short_vertical(long_meta)
    assert ok_long is False
    assert err_long is not None
