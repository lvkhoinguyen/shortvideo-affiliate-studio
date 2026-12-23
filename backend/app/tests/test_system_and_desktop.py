from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import system as system_api
from app.config import WORKSPACE_ROOT, settings
from app.main import app


def test_system_settings_get_and_put_isolated(tmp_path: Path, monkeypatch) -> None:
    fake_env = tmp_path / ".env"
    fake_env.write_text("UNRELATED_VAR=keep_me\nGEMINI_API_KEY=old_key\n", encoding="utf-8")
    monkeypatch.setattr(system_api, "_env_path", lambda: fake_env)

    orig_gemini = settings.gemini_api_key
    orig_gemini_base = settings.gemini_base_url
    orig_gemini_model = settings.gemini_model
    orig_groq = settings.groq_api_key
    orig_country = settings.meta_ad_country
    orig_douyin = settings.douyin_cookie
    orig_bilibili = settings.bilibili_cookie
    orig_whisper = settings.whisper_model

    try:
        client = TestClient(app)
        resp_get = client.get("/api/system/settings")
        assert resp_get.status_code == 200
        body_get = resp_get.json()
        assert "jobs_dir_path" in body_get
        assert "ffmpeg_ok" in body_get

        payload = {
            "gemini_api_key": "test_gemini_123",
            "gemini_base_url": "https://proxy.example.com",
            "gemini_model": "gemini-4-neon",
            "groq_api_key": "test_groq_456",
            "meta_ad_access_token": "",
            "meta_ad_country": "us",
            "douyin_cookie": "ttwid=abc; s_v_web_id=xyz",
            "bilibili_cookie": "SESSDATA=12345",
            "opencut_url": "http://localhost:3000",
            "opencut_dir": "",
            "whisper_model": "small",
            "data_dir": settings.data_dir,
        }
        resp_put = client.put("/api/system/settings", json=payload)
        assert resp_put.status_code == 200
        updated = resp_put.json()
        assert updated["gemini_api_key"] == "test_gemini_123"
        assert updated["gemini_base_url"] == "https://proxy.example.com"
        assert updated["gemini_model"] == "gemini-4-neon"
        assert updated["meta_ad_country"] == "US"
        assert updated["whisper_model"] == "small"
        assert settings.gemini_api_key == "test_gemini_123"
        assert settings.gemini_base_url == "https://proxy.example.com"
        assert settings.gemini_model == "gemini-4-neon"

        env_text = fake_env.read_text(encoding="utf-8")
        assert "UNRELATED_VAR=keep_me" in env_text
        assert "GEMINI_API_KEY=test_gemini_123" in env_text
        assert "GEMINI_BASE_URL=https://proxy.example.com" in env_text
        assert "GEMINI_MODEL=gemini-4-neon" in env_text
        assert 'DOUYIN_COOKIE="ttwid=abc; s_v_web_id=xyz"' in env_text
    finally:
        settings.gemini_api_key = orig_gemini
        settings.gemini_base_url = orig_gemini_base
        settings.gemini_model = orig_gemini_model
        settings.groq_api_key = orig_groq
        settings.meta_ad_country = orig_country
        settings.douyin_cookie = orig_douyin
        settings.bilibili_cookie = orig_bilibili
        settings.whisper_model = orig_whisper
        os.environ["GEMINI_API_KEY"] = orig_gemini
        os.environ["GEMINI_BASE_URL"] = orig_gemini_base
        os.environ["GEMINI_MODEL"] = orig_gemini_model
        os.environ["GROQ_API_KEY"] = orig_groq
        os.environ["META_AD_COUNTRY"] = orig_country
        os.environ["DOUYIN_COOKIE"] = orig_douyin
        os.environ["BILIBILI_COOKIE"] = orig_bilibili
        os.environ["WHISPER_MODEL"] = orig_whisper


def test_spa_serving_and_api_404_guard() -> None:
    client = TestClient(app)
    resp_404 = client.get("/api/definitely-missing-endpoint")
    assert resp_404.status_code == 404

    index_file = WORKSPACE_ROOT / "frontend" / "dist" / "index.html"
    if index_file.exists():
        resp_root = client.get("/")
        assert resp_root.status_code == 200
        assert "ShortVideo 9:16 Studio" in resp_root.text


def test_desktop_port_picker() -> None:
    if str(WORKSPACE_ROOT) not in sys.path:
        sys.path.insert(0, str(WORKSPACE_ROOT))
    import desktop_app

    port = desktop_app.find_free_port(preferred=0)
    assert isinstance(port, int)
    assert port > 0


def test_windows_no_window_subprocess_patch(monkeypatch) -> None:
    import subprocess
    from app.core.subprocess_utils import install_windows_no_window_patch

    install_windows_no_window_patch()
    install_windows_no_window_patch()

    proc = subprocess.run(
        [sys.executable, "-c", "print('ok')"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "ok"

    if os.name == "nt":
        captured_kwargs: list[dict] = []
        orig_popen = subprocess.Popen

        class ProbePopen:
            def __init__(self, *args, **kwargs):
                captured_kwargs.append(kwargs)

        # Verify patched wrapper behavior against a fresh Popen.__init__
        import app.core.subprocess_utils as su

        monkeypatch.setattr(su, "_PATCHED", False)
        monkeypatch.setattr(subprocess.Popen, "__init__", ProbePopen.__init__)
        su.install_windows_no_window_patch()

        subprocess.Popen(["dummy"])
        assert captured_kwargs[-1]["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert captured_kwargs[-1]["startupinfo"] is not None

        subprocess.Popen(["dummy"], creationflags=subprocess.DETACHED_PROCESS)
        assert not (captured_kwargs[-1]["creationflags"] & subprocess.CREATE_NO_WINDOW)
        assert captured_kwargs[-1]["creationflags"] & subprocess.DETACHED_PROCESS

        monkeypatch.setattr(subprocess.Popen, "__init__", orig_popen.__init__)
