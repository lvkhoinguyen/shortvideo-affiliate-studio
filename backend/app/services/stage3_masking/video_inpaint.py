from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from app.config import resolve_ffmpeg_path
from app.models.masking import MaskRegion


def _is_region_active_at(reg: MaskRegion, t_sec: float) -> bool:
    if reg.always_on:
        return True
    if reg.active_intervals:
        return any(float(s) <= t_sec <= float(e) for s, e in reg.active_intervals if float(e) > float(s))
    return float(reg.start_time) <= t_sec <= float(reg.end_time)


def _build_rounded_mask(ph: int, pw: int, ix0: int, iy0: int, w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """Build a rounded-corner binary inpaint mask and smoothly feathered alpha map (0..1)."""
    mask = np.zeros((ph, pw), dtype=np.uint8)
    r = max(2, min(14, int(round(min(w, h) * 0.24))))
    ix1, iy1 = ix0 + w, iy0 + h
    if w <= 2 * r or h <= 2 * r:
        cv2.ellipse(
            mask,
            (ix0 + w // 2, iy0 + h // 2),
            (max(1, w // 2), max(1, h // 2)),
            0,
            0,
            360,
            255,
            -1,
        )
    else:
        cv2.rectangle(mask, (ix0 + r, iy0), (ix1 - r, iy1), 255, -1)
        cv2.rectangle(mask, (ix0, iy0 + r), (ix1, iy1 - r), 255, -1)
        for cx, cy in (
            (ix0 + r, iy0 + r),
            (ix1 - r, iy0 + r),
            (ix0 + r, iy1 - r),
            (ix1 - r, iy1 - r),
        ):
            cv2.circle(mask, (cx, cy), r, 255, -1)

    sigma = max(2.2, min(6.5, float(min(w, h)) * 0.08))
    ksize = max(5, int(round(sigma * 3.0)) | 1)
    alpha = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (ksize, ksize), sigma)
    return mask, alpha[:, :, None]


def _multiscale_inpaint(patch: np.ndarray, mask: np.ndarray, radius: int) -> np.ndarray:
    """
    Fast CPU Telea inpainting: large patches (>180px) are reconstructed smoothly at max 180px
    edge and upscaled back with cubic interpolation for ~20x faster CPU throughput and cleaner fills.
    """
    ph, pw = patch.shape[:2]
    max_edge = max(ph, pw)
    if max_edge > 180:
        scale = 180.0 / float(max_edge)
        sw = max(8, int(round(pw * scale)))
        sh = max(8, int(round(ph * scale)))
        small_patch = cv2.resize(patch, (sw, sh), interpolation=cv2.INTER_AREA)
        small_mask = cv2.resize(mask, (sw, sh), interpolation=cv2.INTER_NEAREST)
        recon_small = cv2.inpaint(small_patch, small_mask, max(3, radius), cv2.INPAINT_TELEA)
        return cv2.resize(recon_small, (pw, ph), interpolation=cv2.INTER_CUBIC)

    return cv2.inpaint(patch, mask, radius, cv2.INPAINT_TELEA)


def _estimate_border_noise_std(patch: np.ndarray, mask: np.ndarray) -> float:
    """Estimate natural film/video grain amplitude from the clean outer ring around the mask."""
    outer = mask == 0
    if int(np.count_nonzero(outer)) < 24:
        return 0.0
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)
    blurred = cv2.GaussianBlur(gray, (5, 5), 1.0)
    high_freq = gray - blurred
    noise = float(np.std(high_freq[outer]))
    return max(0.0, min(2.8, noise * 0.65))


def inpaint_video_regions(
    source_mp4: Path,
    out_mp4: Path,
    regions: list[MaskRegion],
    *,
    radius: int = 4,
    keep_source_audio: bool = True,
    crop_rect: Optional[tuple[int, int, int, int]] = None,
) -> Path:
    """
    CPU-fast ROI-cropped multi-scale OpenCV inpainting with rounded feathered blending,
    border-matched micro-grain, and temporal anti-flicker stabilization.
    Optionally applies crop_rect=(cx, cy, cw, ch) resized back to (width, height) in-pass
    so Smart Edge Crop removes edge watermarks cleanly with exact coordinate alignment.
    """
    active = [r for r in regions if r.enabled and r.method == "inpaint" and r.w >= 4 and r.h >= 4]
    if not active and crop_rect is None:
        raise ValueError("No enabled 'inpaint' regions or crop_rect provided.")

    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    cap = cv2.VideoCapture(str(source_mp4))
    if not cap.isOpened():
        raise RuntimeError(f"Không mở được video để inpaint: {source_mp4}")

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    if fps <= 1.0 or fps > 120.0:
        fps = 30.0
    if width <= 4 or height <= 4:
        cap.release()
        raise RuntimeError(f"Kích thước video không hợp lệ ({width}x{height}).")

    # Precompute clamped ROI patch specs, rounded feathered alpha masks, and temporal caches
    patch_specs: list[tuple[MaskRegion, int, int, int, int, np.ndarray, np.ndarray, np.ndarray]] = []
    pad = max(14, int(radius) * 4)
    for reg in active:
        x = max(0, min(int(reg.x), width - 4))
        y = max(0, min(int(reg.y), height - 4))
        w = max(4, min(int(reg.w), width - x))
        h = max(4, min(int(reg.h), height - y))

        px0 = max(0, x - pad)
        py0 = max(0, y - pad)
        px1 = min(width, x + w + pad)
        py1 = min(height, y + h + pad)

        pw = px1 - px0
        ph = py1 - py0
        ix0, iy0 = x - px0, y - py0
        mask, alpha = _build_rounded_mask(ph, pw, ix0, iy0, w, h)
        outer_bool = mask == 0
        patch_specs.append((reg, px0, py0, px1, py1, mask, alpha, outer_bool))

    prev_recon: dict[str, np.ndarray] = {}
    prev_border: dict[str, np.ndarray] = {}
    rng = np.random.default_rng(42)

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_video = out_mp4.with_name(f"{out_mp4.stem}.raw_inpaint.mp4")

    enc_cmd: list[str] = [
        ffmpeg,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        f"{fps:.4f}",
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(tmp_video),
    ]

    proc = subprocess.Popen(
        enc_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    frame_idx = 0
    try:
        assert proc.stdin is not None
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            if crop_rect is not None:
                cx, cy, cw, ch = crop_rect
                cropped = frame[cy : cy + ch, cx : cx + cw]
                frame = cv2.resize(cropped, (width, height), interpolation=cv2.INTER_LANCZOS4)

            t_sec = frame_idx / fps
            for reg, px0, py0, px1, py1, mask, alpha, outer_bool in patch_specs:
                if not _is_region_active_at(reg, t_sec):
                    prev_recon.pop(reg.id, None)
                    prev_border.pop(reg.id, None)
                    continue
                patch = frame[py0:py1, px0:px1]

                # Static-context reuse + temporal anti-flicker smoothing
                has_outer = bool(np.any(outer_bool))
                cur_border: Optional[np.ndarray] = None
                border_diff = 999.0
                pr = prev_recon.get(reg.id)
                pb = prev_border.get(reg.id)
                if has_outer:
                    cur_border = patch[outer_bool].astype(np.float32).mean(axis=0)
                    if pb is not None and pr is not None and pr.shape == patch.shape:
                        border_diff = float(np.mean(np.abs(cur_border - pb)))

                if pr is not None and pr.shape == patch.shape and border_diff < 2.2:
                    reconstructed = pr
                else:
                    reconstructed = _multiscale_inpaint(patch, mask, radius).astype(np.float32)
                    if pr is not None and pr.shape == reconstructed.shape and border_diff < 8.5:
                        reconstructed = 0.65 * reconstructed + 0.35 * pr
                    prev_recon[reg.id] = reconstructed

                if cur_border is not None:
                    prev_border[reg.id] = cur_border

                # Subtle border-matched micro-grain to avoid smooth "plastic" smudge look
                noise_std = _estimate_border_noise_std(patch, mask)
                if noise_std >= 0.45:
                    grain = rng.normal(0.0, noise_std, size=reconstructed.shape).astype(np.float32)
                    reconstructed = reconstructed + grain * alpha

                blended = reconstructed * alpha + patch.astype(np.float32) * (1.0 - alpha)
                frame[py0:py1, px0:px1] = np.clip(blended, 0, 255).astype(np.uint8)

            proc.stdin.write(frame.tobytes())
            frame_idx += 1
        proc.stdin.close()
        stderr_data = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        ret = proc.wait(timeout=180)
        if ret != 0 or not tmp_video.exists():
            raise RuntimeError(f"FFmpeg inpaint encode thất bại ({ret}): {stderr_data[-400:]}")
    except Exception:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        proc.kill()
        tmp_video.unlink(missing_ok=True)
        raise
    finally:
        cap.release()

    if keep_source_audio:
        mux_cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(tmp_video),
            "-i",
            str(source_mp4),
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
            "-c:v",
            "copy",
            "-c:a",
            "copy",
            str(out_mp4),
        ]
        mux = subprocess.run(mux_cmd, capture_output=True, text=True, check=False, timeout=60)
        tmp_video.unlink(missing_ok=True)
        if mux.returncode != 0 or not out_mp4.exists():
            raise RuntimeError(f"Mux audio sau inpaint thất bại: {mux.stderr[-400:]}")
    else:
        shutil.move(str(tmp_video), str(out_mp4))

    return out_mp4
