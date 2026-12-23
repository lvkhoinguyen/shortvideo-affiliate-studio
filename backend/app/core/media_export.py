from __future__ import annotations

import json
import os
import struct
import subprocess
from pathlib import Path
from typing import Optional

from app.config import resolve_ffmpeg_path, resolve_ffprobe_path
from app.models.media import VideoMeta


def _parse_fps(rate_str: Optional[str]) -> float:
    if not rate_str or rate_str in ("0/0", "N/A"):
        return 0.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            return round(num / den, 3) if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def _extract_rotation(video_stream: dict) -> int:
    tags = video_stream.get("tags") or {}
    rotate = tags.get("rotate")
    if rotate is not None:
        try:
            return int(float(rotate))
        except (ValueError, TypeError):
            pass
    for side in video_stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(float(side["rotation"]))
            except (ValueError, TypeError):
                pass
    return 0


def check_faststart(file_path: Path) -> bool:
    """Inspect top-level MP4 boxes to confirm `moov` appears before `mdat`."""
    try:
        file_size = file_path.stat().st_size
        moov_offset: Optional[int] = None
        mdat_offset: Optional[int] = None
        offset = 0
        with file_path.open("rb") as f:
            while offset + 8 <= file_size:
                f.seek(offset)
                header = f.read(8)
                if len(header) < 8:
                    break
                size, box_type = struct.unpack(">I4s", header)
                box_name = box_type.decode("ascii", errors="ignore")
                if size == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                elif size == 0:
                    size = file_size - offset

                if box_name == "moov" and moov_offset is None:
                    moov_offset = offset
                elif box_name == "mdat" and mdat_offset is None:
                    mdat_offset = offset

                if moov_offset is not None and mdat_offset is not None:
                    break
                if size < 8:
                    break
                offset += size
        if moov_offset is None:
            return False
        if mdat_offset is None:
            return True
        return moov_offset < mdat_offset
    except OSError:
        return False


def probe_video(file_path: Path) -> VideoMeta:
    """Inspect a media file using ffprobe and return normalized VideoMeta."""
    ffprobe = resolve_ffprobe_path()
    if not ffprobe:
        raise RuntimeError("ffprobe executable not found. Configure FFPROBE_PATH or place ffprobe.exe in bin/.")
    if not file_path.exists():
        raise FileNotFoundError(f"Video file not found: {file_path}")

    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed ({proc.returncode}): {proc.stderr.strip()}")

    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise RuntimeError(f"No video stream found in {file_path}")
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    rotation = abs(_extract_rotation(video_stream)) % 360
    if rotation in (90, 270):
        width, height = height, width

    duration_raw = video_stream.get("duration") or fmt.get("duration") or 0
    try:
        duration = round(float(duration_raw), 3)
    except (ValueError, TypeError):
        duration = 0.0

    fps = _parse_fps(video_stream.get("avg_frame_rate")) or _parse_fps(video_stream.get("r_frame_rate"))
    aspect_ratio = round(height / width, 3) if width > 0 else 0.0
    size_bytes = int(fmt.get("size") or file_path.stat().st_size)

    return VideoMeta(
        width=width,
        height=height,
        duration=duration,
        fps=fps,
        video_codec=str(video_stream.get("codec_name") or ""),
        audio_codec=str(audio_stream.get("codec_name")) if audio_stream else None,
        pix_fmt=video_stream.get("pix_fmt"),
        size_bytes=size_bytes,
        aspect_ratio=aspect_ratio,
        is_vertical_9_16=height > width > 0,
        is_short=0 < duration <= 60.5,
        has_faststart=check_faststart(file_path),
    )


def validate_short_vertical(
    meta: VideoMeta,
    max_duration: float = 60.5,
) -> tuple[bool, Optional[str]]:
    """Validate that probed video is vertical (height > width) and <= 60.5s."""
    if meta.width <= 0 or meta.height <= 0:
        return False, f"Kích thước video không hợp lệ ({meta.width}x{meta.height})."
    if meta.height <= meta.width:
        return False, f"Video không phải khung dọc 9:16 ({meta.width}x{meta.height})."
    if meta.duration <= 0 or meta.duration > max_duration:
        return False, f"Thời lượng video ({meta.duration:.1f}s) vượt quá giới hạn <= 60s."
    return True, None


def export_standard_mp4(
    input_video: Path,
    output_path: Path,
    *,
    input_audio: Optional[Path] = None,
    video_filter: Optional[str] = None,
    filter_complex: Optional[str] = None,
    video_map_label: Optional[str] = None,
    audio_filter: Optional[str] = None,
    mute_original_audio: bool = False,
    crf: int = 21,
    preset: str = "veryfast",
    audio_bitrate: str = "192k",
    audio_sample_rate: int = 44100,
    target_fps: Optional[int] = None,
    copy_video_if_compatible: bool = False,
    max_long_edge: Optional[int] = 1920,
    max_fps: Optional[float] = 30.0,
    copy_max_fps: Optional[float] = 60.0,
    strip_metadata: bool = True,
    normalize_loudness: bool = False,
    verify: bool = True,
) -> VideoMeta:
    """Export video in standardized MP4 format: H.264 + AAC + yuv420p + faststart."""
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found. Configure FFMPEG_PATH or place ffmpeg.exe in bin/.")
    if not input_video.exists():
        raise FileNotFoundError(f"Input video not found: {input_video}")
    if input_audio is not None and not input_audio.exists():
        raise FileNotFoundError(f"Input audio not found: {input_audio}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = output_path.with_name(f"{output_path.stem}.tmp{output_path.suffix}")

    src_meta: Optional[VideoMeta] = None
    if copy_video_if_compatible or (
        video_filter is None and filter_complex is None and (max_long_edge is not None or max_fps is not None)
    ):
        try:
            src_meta = probe_video(input_video)
        except Exception:
            src_meta = None

    can_stream_copy = bool(
        copy_video_if_compatible
        and src_meta is not None
        and video_filter is None
        and filter_complex is None
        and target_fps is None
        and src_meta.video_codec == "h264"
        and src_meta.pix_fmt == "yuv420p"
        and src_meta.width > 0
        and src_meta.height > 0
        and src_meta.width % 2 == 0
        and src_meta.height % 2 == 0
        and (max_long_edge is None or max(src_meta.width, src_meta.height) <= max_long_edge)
        and (copy_max_fps is None or src_meta.fps <= 0 or src_meta.fps <= copy_max_fps + 5.0)
    )

    cmd: list[str] = [ffmpeg, "-y", "-i", str(input_video)]
    if input_audio is not None:
        cmd.extend(["-i", str(input_audio)])

    even_scale = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    effective_fps = target_fps

    if can_stream_copy:
        v_map = "0:v:0"
    elif filter_complex:
        in_lbl = video_map_label or "vout"
        full_graph = f"{filter_complex};[{in_lbl}]{even_scale}[v_std_out]"
        cmd.extend(["-filter_complex", full_graph])
        v_map = "[v_std_out]"
    else:
        if (
            video_filter is None
            and src_meta is not None
            and max_long_edge is not None
            and max(src_meta.width, src_meta.height) > max_long_edge
        ):
            scale_ratio = max_long_edge / float(max(src_meta.width, src_meta.height))
            new_w = max(2, int(round(src_meta.width * scale_ratio)) // 2 * 2)
            new_h = max(2, int(round(src_meta.height * scale_ratio)) // 2 * 2)
            vf_chain = f"scale={new_w}:{new_h}"
        else:
            vf_chain = f"{video_filter},{even_scale}" if video_filter else even_scale
        cmd.extend(["-vf", vf_chain])
        v_map = "0:v:0"

    if (
        not can_stream_copy
        and effective_fps is None
        and max_fps is not None
        and src_meta is not None
        and src_meta.fps > max_fps + 5.0
    ):
        effective_fps = int(round(max_fps))

    if effective_fps and not can_stream_copy:
        cmd.extend(["-r", str(effective_fps)])

    video_encode_args = (
        ["-c:v", "copy"]
        if can_stream_copy
        else [
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
        ]
    )

    effective_audio_filter = audio_filter
    if normalize_loudness and not mute_original_audio:
        loudnorm_expr = "loudnorm=I=-14:TP=-1.0:LRA=11"
        effective_audio_filter = f"{audio_filter},{loudnorm_expr}" if audio_filter else loudnorm_expr

    if input_audio is not None:
        cmd.extend(["-map", v_map, "-map", "1:a:0"])
        if effective_audio_filter:
            cmd.extend(["-af", effective_audio_filter])
        cmd.extend(video_encode_args)
        cmd.extend([
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ar",
            str(audio_sample_rate),
            "-ac",
            "2",
            "-shortest",
        ])
    elif mute_original_audio:
        cmd.extend(["-map", v_map])
        cmd.extend(video_encode_args)
        cmd.append("-an")
    else:
        cmd.extend(["-map", v_map, "-map", "0:a?"])
        if effective_audio_filter:
            cmd.extend(["-af", effective_audio_filter])
        cmd.extend(video_encode_args)
        cmd.extend([
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ar",
            str(audio_sample_rate),
            "-ac",
            "2",
        ])

    if strip_metadata:
        cmd.extend(["-map_metadata", "-1", "-map_chapters", "-1"])

    cmd.extend(["-movflags", "+faststart", str(tmp_output)])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
    if proc.returncode != 0:
        if tmp_output.exists():
            tmp_output.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg export failed ({proc.returncode}): {proc.stderr[-1000:]}")

    os.replace(tmp_output, output_path)

    meta = probe_video(output_path)
    if verify:
        if meta.video_codec != "h264":
            raise RuntimeError(f"Exported video codec mismatch: expected h264, got {meta.video_codec}")
        if meta.pix_fmt != "yuv420p":
            raise RuntimeError(f"Exported pix_fmt mismatch: expected yuv420p, got {meta.pix_fmt}")
        if meta.audio_codec is not None and meta.audio_codec != "aac":
            raise RuntimeError(f"Exported audio codec mismatch: expected aac, got {meta.audio_codec}")
        if not meta.has_faststart:
            raise RuntimeError("Exported MP4 does not have faststart (moov before mdat).")
    return meta
