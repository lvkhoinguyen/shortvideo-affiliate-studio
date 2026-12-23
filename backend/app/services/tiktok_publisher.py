from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from app.config import resolve_ffmpeg_path, resolve_ffprobe_path, settings
from app.core.job_store import JobStore
from app.core.media_export import export_standard_mp4, probe_video
from app.models.tiktok import (
    TikTokAccountStatusResponse,
    TikTokOpenStudioResponse,
    TikTokPublishRequest,
    TikTokPublishStatus,
    TikTokPublishTaskRecord,
    TikTokVideoPreflight,
)

TIKTOK_STUDIO_UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
TIKTOK_FALLBACK_UPLOAD_URL = "https://www.tiktok.com/creator-center/upload"
_AUTH_COOKIE_NAMES = {"sessionid", "sid_tt", "sessionid_ss"}
_MAX_HISTORY = 100

_state_lock = threading.RLock()
_browser_lock = threading.Lock()
_login_in_progress = False
_login_message = ""
_active_publish_id: Optional[str] = None
_publish_tasks: dict[str, TikTokPublishTaskRecord] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_state() -> dict[str, Any]:
    return {
        "connected": False,
        "account_name": "",
        "last_login_at": None,
        "publish_history": [],
    }


def _load_state() -> dict[str, Any]:
    path = settings.tiktok_state_path
    with _state_lock:
        if not path.exists():
            return _default_state()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return _default_state()
            state = _default_state()
            state["connected"] = bool(data.get("connected", False))
            state["account_name"] = str(data.get("account_name") or "")
            state["last_login_at"] = data.get("last_login_at")
            hist = data.get("publish_history")
            state["publish_history"] = hist if isinstance(hist, list) else []
            return state
        except Exception:
            return _default_state()


def _save_state(state: dict[str, Any]) -> None:
    path = settings.tiktok_state_path
    with _state_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        hist = state.get("publish_history")
        if isinstance(hist, list) and len(hist) > _MAX_HISTORY:
            state["publish_history"] = hist[-_MAX_HISTORY:]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def _upsert_task_record(task: TikTokPublishTaskRecord) -> None:
    with _state_lock:
        _publish_tasks[task.publish_id] = task
        state = _load_state()
        hist: list[dict[str, Any]] = list(state.get("publish_history") or [])
        payload = task.model_dump()
        replaced = False
        for i, item in enumerate(hist):
            if isinstance(item, dict) and item.get("publish_id") == task.publish_id:
                hist[i] = payload
                replaced = True
                break
        if not replaced:
            hist.append(payload)
        state["publish_history"] = hist[-_MAX_HISTORY:]
        _save_state(state)


def _update_task(
    publish_id: str,
    *,
    status: Optional[TikTokPublishStatus] = None,
    detail: Optional[str] = None,
    error: Optional[str] = None,
    published_at: Optional[str] = None,
) -> Optional[TikTokPublishTaskRecord]:
    with _state_lock:
        existing = _publish_tasks.get(publish_id)
        if existing is None:
            state = _load_state()
            for raw in reversed(state.get("publish_history") or []):
                if isinstance(raw, dict) and raw.get("publish_id") == publish_id:
                    existing = TikTokPublishTaskRecord(**raw)
                    break
        if existing is None:
            return None
        updated = existing.model_copy(
            update={
                "status": status if status is not None else existing.status,
                "detail": detail if detail is not None else existing.detail,
                "error": error if error is not None else existing.error,
                "published_at": published_at if published_at is not None else existing.published_at,
                "updated_at": _now_iso(),
            }
        )
        _upsert_task_record(updated)
        return updated


def get_published_output_map() -> dict[str, str]:
    """Return mapping of '{job_id}:{relative_path}' -> latest published_at ISO string."""
    state = _load_state()
    result: dict[str, str] = {}
    for raw in state.get("publish_history") or []:
        if not isinstance(raw, dict):
            continue
        if raw.get("status") != "published":
            continue
        job_id = str(raw.get("job_id") or "")
        rel_path = str(raw.get("relative_path") or "")
        pub_at = str(raw.get("published_at") or raw.get("updated_at") or "")
        if job_id and rel_path:
            key = f"{job_id}:{rel_path}"
            if pub_at >= result.get(key, ""):
                result[key] = pub_at
    return result


def get_publish_task(publish_id: str) -> Optional[TikTokPublishTaskRecord]:
    with _state_lock:
        if publish_id in _publish_tasks:
            return _publish_tasks[publish_id]
        state = _load_state()
        for raw in reversed(state.get("publish_history") or []):
            if isinstance(raw, dict) and raw.get("publish_id") == publish_id:
                try:
                    return TikTokPublishTaskRecord(**raw)
                except Exception:
                    return None
    return None


def _check_playwright_env() -> tuple[bool, bool]:
    """Check (playwright_available, chromium_installed) without launching a browser."""
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception:
        return False, False

    try:
        # Look for Chromium binaries under Playwright's cache directory on disk.
        cache_roots: list[Path] = []
        env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        if env_path and env_path != "0":
            cache_roots.append(Path(env_path))
        if os.name == "nt":
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                cache_roots.append(Path(local_app) / "ms-playwright")
        elif sys.platform == "darwin":
            cache_roots.append(Path.home() / "Library" / "Caches" / "ms-playwright")
        else:
            cache_roots.append(Path.home() / ".cache" / "ms-playwright")

        for root in cache_roots:
            if not root.exists():
                continue
            for pattern in (
                "chromium-*/chrome-win*/chrome.exe",
                "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
                "chromium-*/chrome-linux*/chrome",
                "chromium_headless_shell-*/*/chrome*",
            ):
                if any(root.glob(pattern)):
                    return True, True
        return True, False
    except Exception:
        return True, False


def _recent_tasks_from_state(state: dict[str, Any], limit: int = 10) -> list[TikTokPublishTaskRecord]:
    out: list[TikTokPublishTaskRecord] = []
    for raw in reversed(state.get("publish_history") or []):
        if not isinstance(raw, dict):
            continue
        try:
            out.append(TikTokPublishTaskRecord(**raw))
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


def get_tiktok_status() -> TikTokAccountStatusResponse:
    pw_ok, chrome_ok = _check_playwright_env()
    with _state_lock:
        state = _load_state()
        active_task = (
            _publish_tasks.get(_active_publish_id) if _active_publish_id else None
        )
        recent = _recent_tasks_from_state(state, limit=10)
        return TikTokAccountStatusResponse(
            connected=bool(state.get("connected", False)),
            account_name=str(state.get("account_name") or ""),
            last_login_at=state.get("last_login_at"),
            playwright_available=pw_ok,
            chromium_installed=chrome_ok,
            profile_path=str(settings.tiktok_profile_path.resolve()),
            login_in_progress=_login_in_progress,
            login_message=_login_message,
            active_publish=active_task,
            recent_publishes=recent,
        )


def validate_video_for_tiktok(file_path: Path) -> TikTokVideoPreflight:
    errors: list[str] = []
    warnings: list[str] = []

    if not file_path.exists() or not file_path.is_file():
        return TikTokVideoPreflight(
            ready=False,
            errors=[f"Không tìm thấy file video: {file_path.name}"],
        )

    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        return TikTokVideoPreflight(
            ready=False,
            errors=["File video rỗng (0 bytes)."],
            size_bytes=0,
        )

    if file_path.suffix.lower() != ".mp4":
        warnings.append(f"Định dạng hiện tại là {file_path.suffix}; nên dùng .mp4 (H.264/AAC).")

    if not resolve_ffprobe_path():
        warnings.append("Chưa tìm thấy ffprobe để kiểm tra codec chi tiết.")
        return TikTokVideoPreflight(
            ready=True,
            warnings=warnings,
            errors=errors,
            size_bytes=size_bytes,
            video_codec="unknown",
        )

    try:
        meta = probe_video(file_path)
    except Exception as exc:
        warnings.append(f"Không đọc được metadata video bằng ffprobe: {exc}")
        return TikTokVideoPreflight(
            ready=True,
            warnings=warnings,
            errors=errors,
            size_bytes=size_bytes,
            video_codec="unknown",
        )

    if meta.video_codec != "h264":
        warnings.append(f"Video codec là {meta.video_codec} (khuyên dùng h264; sẽ tự chuyển khi đăng).")
    if meta.pix_fmt and meta.pix_fmt != "yuv420p":
        warnings.append(f"Pixel format là {meta.pix_fmt} (khuyên dùng yuv420p; sẽ tự chuyển khi đăng).")
    if meta.audio_codec is not None and meta.audio_codec != "aac":
        warnings.append(f"Audio codec là {meta.audio_codec} (khuyên dùng aac; sẽ tự chuyển khi đăng).")
    if not meta.has_faststart:
        warnings.append("MP4 chưa tối ưu faststart (moov trước mdat); sẽ tự tối ưu khi đăng.")
    if not (meta.height > meta.width > 0):
        warnings.append(f"Video không phải khung dọc 9:16 ({meta.width}x{meta.height}).")

    if meta.duration <= 0:
        errors.append("Thời lượng video không hợp lệ (<= 0s).")
    elif meta.duration < 1.0:
        errors.append(f"Video quá ngắn ({meta.duration:.1f}s < 1s) để đăng TikTok.")
    elif meta.duration < 3.0:
        warnings.append(f"Video khá ngắn ({meta.duration:.1f}s); nên >= 3s để giữ tương tác tốt.")
    elif meta.duration > 600.0:
        warnings.append(f"Video dài ({meta.duration:.0f}s > 10 phút); kiểm tra giới hạn tài khoản TikTok.")

    return TikTokVideoPreflight(
        ready=len(errors) == 0,
        warnings=warnings,
        errors=errors,
        width=meta.width or None,
        height=meta.height or None,
        duration=meta.duration or None,
        size_bytes=size_bytes,
        video_codec=meta.video_codec,
        audio_codec=meta.audio_codec,
        has_faststart=meta.has_faststart,
    )


def ensure_tiktok_ready_file(file_path: Path) -> Path:
    """Return a TikTok-compliant MP4 path, converting to a sibling _tiktok_ready.mp4 if needed."""
    preflight = validate_video_for_tiktok(file_path)
    needs_transcode = (
        file_path.suffix.lower() != ".mp4"
        or (preflight.video_codec not in ("", "unknown", "h264"))
        or (preflight.audio_codec not in (None, "aac"))
        or (preflight.video_codec == "h264" and not preflight.has_faststart)
    )
    if not needs_transcode or not resolve_ffmpeg_path():
        return file_path

    ready_path = file_path.with_name(f"{file_path.stem}_tiktok_ready.mp4")
    if ready_path.exists() and ready_path.stat().st_mtime >= file_path.stat().st_mtime:
        return ready_path

    export_standard_mp4(
        file_path,
        ready_path,
        copy_video_if_compatible=True,
        strip_metadata=True,
        normalize_loudness=False,
        verify=False,
    )
    return ready_path


def _has_tiktok_auth_cookie(context: Any) -> bool:
    try:
        cookies = context.cookies(["https://www.tiktok.com", "https://tiktok.com"])
        for c in cookies:
            name = str(c.get("name") or "").lower()
            val = str(c.get("value") or "").strip()
            if name in _AUTH_COOKIE_NAMES and val:
                return True
    except Exception:
        return False
    return False


def _try_extract_account_name(page: Any) -> str:
    selectors = [
        '[data-e2e="nav-profile"]',
        '[data-e2e="profile-icon"] img',
        'img[alt*="avatar" i]',
        'a[href^="/@"]',
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() == 0:
                continue
            href = loc.get_attribute("href") if sel.startswith("a[") else None
            if href and href.startswith("/@"):
                return href.lstrip("/").split("?", 1)[0][:64]
            alt = loc.get_attribute("alt")
            if alt and len(alt.strip()) >= 2:
                return alt.strip()[:64]
        except Exception:
            continue
    return ""


def _set_login_status(in_progress: bool, message: str) -> None:
    global _login_in_progress, _login_message
    with _state_lock:
        _login_in_progress = in_progress
        _login_message = message


def _login_worker() -> None:
    if not _browser_lock.acquire(blocking=False):
        _set_login_status(False, "Đang có tác vụ trình duyệt TikTok khác chạy. Vui lòng chờ hoàn tất.")
        return

    _set_login_status(True, "Đang mở trình duyệt TikTok Studio để đăng nhập...")
    context = None
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(settings.tiktok_profile_path.resolve()),
                headless=False,
                viewport={"width": 1280, "height": 860},
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(TIKTOK_STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                page.goto("https://www.tiktok.com/login", wait_until="domcontentloaded", timeout=60000)

            _set_login_status(
                True,
                "Vui lòng đăng nhập tài khoản TikTok trong cửa sổ trình duyệt vừa mở (hệ thống sẽ tự nhận khi hoàn tất).",
            )

            deadline = time.time() + 300.0
            logged_in = False
            account_name = ""
            while time.time() < deadline:
                if not context.pages:
                    break
                cur_page = context.pages[0]
                if cur_page.is_closed():
                    break
                cur_url = (cur_page.url or "").lower()
                if _has_tiktok_auth_cookie(context) and "/login" not in cur_url:
                    logged_in = True
                    account_name = _try_extract_account_name(cur_page)
                    break
                time.sleep(2.0)

            if logged_in:
                state = _load_state()
                state["connected"] = True
                if account_name:
                    state["account_name"] = account_name
                elif not state.get("account_name"):
                    state["account_name"] = "Tài khoản TikTok đã kết nối"
                state["last_login_at"] = _now_iso()
                _save_state(state)
                _set_login_status(False, "Đã kết nối tài khoản TikTok thành công!")
                time.sleep(1.5)
            else:
                _set_login_status(False, "Chưa hoàn tất đăng nhập TikTok (hết thời gian chờ hoặc đã đóng cửa sổ).")
            try:
                context.close()
            except Exception:
                pass
    except Exception as exc:
        _set_login_status(False, f"Không thể mở trình duyệt đăng nhập TikTok: {exc}")
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
    finally:
        _browser_lock.release()


def start_tiktok_login() -> TikTokAccountStatusResponse:
    with _state_lock:
        if _login_in_progress:
            return get_tiktok_status()
    t = threading.Thread(target=_login_worker, name="tiktok-login", daemon=True)
    t.start()
    time.sleep(0.1)
    return get_tiktok_status()


def logout_tiktok() -> TikTokAccountStatusResponse:
    with _state_lock:
        state = _load_state()
        state["connected"] = False
        state["account_name"] = ""
        state["last_login_at"] = None
        _save_state(state)

    if _browser_lock.acquire(blocking=False):
        try:
            profile_dir = settings.tiktok_profile_path
            if profile_dir.exists():
                shutil.rmtree(profile_dir, ignore_errors=True)
            profile_dir.mkdir(parents=True, exist_ok=True)
        finally:
            _browser_lock.release()

    _set_login_status(False, "Đã ngắt kết nối tài khoản TikTok.")
    return get_tiktok_status()


def _find_across_frames(page: Any, selectors: list[str], timeout_ms: int = 1000) -> Optional[Any]:
    targets = [page] + [f for f in page.frames if f != page.main_frame]
    for sel in selectors:
        for target in targets:
            try:
                loc = target.locator(sel).first
                if loc.count() > 0:
                    loc.wait_for(state="attached", timeout=timeout_ms)
                    return loc
            except Exception:
                continue
    return None


def _try_select_privacy(page: Any, privacy: str) -> None:
    label_map = {
        "public": ["Everyone", "Public", "Mọi người", "Công khai"],
        "friends": ["Friends", "Bạn bè"],
        "private": ["Only you", "Private", "Chỉ mình tôi"],
    }
    labels = label_map.get(privacy, label_map["public"])
    targets = [page] + [f for f in page.frames if f != page.main_frame]

    # Try opening the "Who can watch this video" dropdown first (best-effort)
    dropdown_triggers = [
        'button:has-text("Everyone")',
        'button:has-text("Friends")',
        'button:has-text("Only you")',
        'button:has-text("Mọi người")',
        'button:has-text("Bạn bè")',
        'button:has-text("Chỉ mình tôi")',
        '[data-e2e="who-can-watch-select"]',
    ]
    for target in targets:
        try:
            opened = False
            for trig in dropdown_triggers:
                loc = target.locator(trig).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=3000)
                    opened = True
                    break
            if not opened:
                continue
            time.sleep(0.4)
            for lbl in labels:
                opt = target.locator(f'[role="option"]:has-text("{lbl}"), div:text-is("{lbl}"), span:text-is("{lbl}")').first
                if opt.count() > 0 and opt.is_visible():
                    opt.click(timeout=3000)
                    return
        except Exception:
            continue


def _is_post_success(page: Any) -> bool:
    cur_url = (page.url or "").lower()
    if "/tiktokstudio/content" in cur_url or "/creator-center/content" in cur_url:
        return True
    success_phrases = [
        "Your video has been uploaded",
        "Video has been uploaded",
        "Manage your posts",
        "Video của bạn đã được tải lên",
        "Đã tải lên",
        "Quản lý bài đăng",
    ]
    targets = [page] + [f for f in page.frames if f != page.main_frame]
    for target in targets:
        for phrase in success_phrases:
            try:
                loc = target.get_by_text(phrase, exact=False).first
                if loc.count() > 0 and loc.is_visible():
                    return True
            except Exception:
                continue
    return False


def _publish_worker(publish_id: str, req: TikTokPublishRequest, raw_file_path: Path) -> None:
    global _active_publish_id
    if not _browser_lock.acquire(blocking=False):
        _update_task(
            publish_id,
            status="failed",
            detail="Trình duyệt TikTok đang bận với một tác vụ khác.",
            error="Đang có phiên đăng nhập hoặc đăng video khác đang mở. Vui lòng đóng hoặc chờ xong rồi thử lại.",
        )
        return

    context = None
    try:
        _update_task(publish_id, status="validating", detail="Đang kiểm tra chuẩn video (9:16, H.264/AAC, faststart)...")
        preflight = validate_video_for_tiktok(raw_file_path)
        if not preflight.ready:
            _update_task(
                publish_id,
                status="failed",
                detail="Video chưa đạt yêu cầu đăng TikTok.",
                error="; ".join(preflight.errors) or "Video không hợp lệ.",
            )
            return

        upload_path = ensure_tiktok_ready_file(raw_file_path)

        _update_task(publish_id, status="launching_browser", detail="Đang mở TikTok Studio trên trình duyệt...")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(settings.tiktok_profile_path.resolve()),
                headless=False,
                viewport={"width": 1280, "height": 860},
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(TIKTOK_STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                page.goto(TIKTOK_FALLBACK_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)

            time.sleep(1.5)
            cur_url = (page.url or "").lower()
            if "/login" in cur_url or not _has_tiktok_auth_cookie(context):
                _update_task(
                    publish_id,
                    status="login_required",
                    detail=(
                        "Vui lòng đăng nhập TikTok trong cửa sổ trình duyệt vừa mở — "
                        "hệ thống sẽ tự động tải video lên ngay sau khi bạn đăng nhập."
                    ),
                )
                deadline = time.time() + 240.0
                logged_in = False
                while time.time() < deadline:
                    if not context.pages or page.is_closed():
                        break
                    u = (page.url or "").lower()
                    if _has_tiktok_auth_cookie(context) and "/login" not in u:
                        logged_in = True
                        break
                    time.sleep(2.0)

                if not logged_in:
                    _update_task(
                        publish_id,
                        status="failed",
                        detail="Chưa đăng nhập TikTok.",
                        error="Bạn chưa hoàn tất đăng nhập TikTok trong thời gian chờ.",
                    )
                    return

                state = _load_state()
                state["connected"] = True
                if not state.get("account_name"):
                    state["account_name"] = _try_extract_account_name(page) or "Tài khoản TikTok đã kết nối"
                state["last_login_at"] = _now_iso()
                _save_state(state)

                try:
                    page.goto(TIKTOK_STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
                except Exception:
                    page.goto(TIKTOK_FALLBACK_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
                time.sleep(1.5)

            _update_task(publish_id, status="uploading", detail="Đang tải file video MP4 lên TikTok Studio...")
            file_input = None
            wait_end = time.time() + 45.0
            while time.time() < wait_end:
                if not context.pages or page.is_closed():
                    break
                file_input = _find_across_frames(page, ['input[type="file"]'], timeout_ms=800)
                if file_input is not None:
                    break
                time.sleep(1.0)

            if file_input is None:
                _update_task(
                    publish_id,
                    status="failed",
                    detail="Không tìm thấy ô tải video trên TikTok Studio.",
                    error="TikTok Studio có thể đang tải chậm hoặc đổi giao diện. Hãy thử nút 'Mở TikTok Studio + Chọn file (Thủ công)'.",
                )
                return

            file_input.set_input_files(str(upload_path.resolve()))

            _update_task(publish_id, status="filling_caption", detail="Video đã nạp. Đang chờ khung Caption để điền tự động...")
            caption_selectors = [
                '[data-e2e="caption-editor"] [contenteditable="true"]',
                '[data-e2e="caption-editor"]',
                '.public-DraftEditor-content',
                'div[contenteditable="true"]',
            ]
            editor = None
            ed_end = time.time() + 60.0
            while time.time() < ed_end:
                if not context.pages or page.is_closed():
                    break
                editor = _find_across_frames(page, caption_selectors, timeout_ms=800)
                if editor is not None:
                    try:
                        if editor.is_visible():
                            break
                    except Exception:
                        pass
                time.sleep(1.2)

            if editor is not None and req.caption.strip():
                try:
                    editor.click(timeout=5000)
                    time.sleep(0.3)
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
                    time.sleep(0.2)
                    page.keyboard.insert_text(req.caption.strip())
                    time.sleep(0.5)
                except Exception:
                    pass

            _try_select_privacy(page, req.privacy)

            if req.mode == "auto_post":
                _update_task(publish_id, status="posting", detail="Đang chờ TikTok xử lý video và bấm nút Đăng tự động...")
                post_selectors = [
                    '[data-e2e="post_video_button"]',
                    'button:has-text("Post")',
                    'button:has-text("Đăng")',
                ]
                post_btn = None
                post_deadline = time.time() + 120.0
                while time.time() < post_deadline:
                    if not context.pages or page.is_closed():
                        break
                    cand = _find_across_frames(page, post_selectors, timeout_ms=800)
                    if cand is not None:
                        try:
                            disabled_attr = cand.get_attribute("disabled")
                            aria_dis = cand.get_attribute("aria-disabled")
                            if cand.is_visible() and cand.is_enabled() and disabled_attr is None and aria_dis != "true":
                                post_btn = cand
                                break
                        except Exception:
                            pass
                    time.sleep(2.0)

                if post_btn is None:
                    _update_task(
                        publish_id,
                        status="awaiting_user_post",
                        detail=(
                            "Không thể tự bấm nút Đăng (video có thể cần xác nhận thêm). "
                            "Video & Caption đã được điền sẵn — hãy kiểm tra và bấm Đăng trên trình duyệt."
                        ),
                    )
                else:
                    post_btn.click(timeout=8000)
                    confirm_deadline = time.time() + 45.0
                    confirmed = False
                    while time.time() < confirm_deadline:
                        if not context.pages or page.is_closed():
                            break
                        if _is_post_success(page):
                            confirmed = True
                            break
                        time.sleep(1.5)
                    if confirmed:
                        now = _now_iso()
                        _update_task(
                            publish_id,
                            status="published",
                            detail="Đã đăng video lên TikTok thành công!",
                            published_at=now,
                        )
                        time.sleep(1.5)
                        return
                    _update_task(
                        publish_id,
                        status="awaiting_user_post",
                        detail="Đã bấm Đăng. Hãy kiểm tra xác nhận trên cửa sổ trình duyệt TikTok Studio.",
                    )

            else:
                _update_task(
                    publish_id,
                    status="awaiting_user_post",
                    detail=(
                        "Video và Caption đã được điền sẵn trên TikTok Studio! "
                        "Hãy kiểm tra (hoặc gắn link TikTok Shop) và bấm nút Đăng trên trình duyệt."
                    ),
                )

            # Keep browser open so user can finish review/posting (up to 10 minutes).
            watch_deadline = time.time() + 600.0
            while time.time() < watch_deadline:
                if not context.pages:
                    break
                alive = [pg for pg in context.pages if not pg.is_closed()]
                if not alive:
                    break
                if _is_post_success(alive[0]):
                    now = _now_iso()
                    _update_task(
                        publish_id,
                        status="published",
                        detail="Phát hiện video đã được đăng lên TikTok thành công!",
                        published_at=now,
                    )
                    time.sleep(2.0)
                    break
                time.sleep(2.0)
    except Exception as exc:
        _update_task(
            publish_id,
            status="failed",
            detail="Quá trình đăng TikTok gặp lỗi.",
            error=str(exc),
        )
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        with _state_lock:
            if _active_publish_id == publish_id:
                _active_publish_id = None
        _browser_lock.release()


def start_tiktok_publish(req: TikTokPublishRequest) -> TikTokPublishTaskRecord:
    global _active_publish_id
    store = JobStore()
    file_path = store.get_artifact_path(req.job_id, req.relative_path)
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file video: {req.relative_path}")

    now = _now_iso()
    task = TikTokPublishTaskRecord(
        publish_id=f"pub_{uuid4().hex[:10]}",
        job_id=req.job_id,
        relative_path=req.relative_path,
        filename=file_path.name,
        caption=req.caption,
        privacy=req.privacy,
        mode=req.mode,
        status="queued",
        detail="Đã tạo tác vụ đăng TikTok, đang khởi chạy...",
        created_at=now,
        updated_at=now,
    )
    with _state_lock:
        _active_publish_id = task.publish_id
    _upsert_task_record(task)

    t = threading.Thread(
        target=_publish_worker,
        args=(task.publish_id, req, file_path),
        name=f"tiktok-publish-{task.publish_id}",
        daemon=True,
    )
    t.start()
    return task


def open_tiktok_studio_with_file(job_id: str, relative_path: str) -> TikTokOpenStudioResponse:
    store = JobStore()
    file_path = store.get_artifact_path(job_id, relative_path).resolve()
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file video: {relative_path}")

    opened_browser = False
    opened_folder = False
    try:
        opened_browser = bool(webbrowser.open(TIKTOK_STUDIO_UPLOAD_URL))
    except Exception:
        opened_browser = False

    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", f"/select,{file_path}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(file_path)])
        else:
            subprocess.Popen(["xdg-open", str(file_path.parent)])
        opened_folder = True
    except Exception:
        opened_folder = False

    return TikTokOpenStudioResponse(
        opened_browser=opened_browser,
        opened_folder=opened_folder,
        file_path=str(file_path),
        studio_url=TIKTOK_STUDIO_UPLOAD_URL,
    )
