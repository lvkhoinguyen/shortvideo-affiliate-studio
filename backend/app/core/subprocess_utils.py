from __future__ import annotations

import os
import subprocess
from typing import Any

_PATCHED = False


def install_windows_no_window_patch() -> None:
    """
    On Windows GUI/pythonw runs, hide console windows spawned by child processes
    (ffmpeg, ffprobe, yt-dlp, playwright, demucs, etc.) so black terminal windows
    do not flash on screen during video processing.
    """
    global _PATCHED
    if _PATCHED or os.name != "nt":
        return

    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    create_new_console = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    detached_process = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    startf_useshowwindow = getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
    sw_hide = getattr(subprocess, "SW_HIDE", 0)

    orig_init = subprocess.Popen.__init__

    def _patched_popen_init(self: subprocess.Popen[Any], *args: Any, **kwargs: Any) -> None:
        flags = int(kwargs.get("creationflags", 0) or 0)
        if not (flags & (create_new_console | detached_process)):
            kwargs["creationflags"] = flags | create_no_window
            if kwargs.get("startupinfo") is None:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= startf_useshowwindow
                si.wShowWindow = sw_hide
                kwargs["startupinfo"] = si
        orig_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _patched_popen_init  # type: ignore[method-assign]
    _PATCHED = True
