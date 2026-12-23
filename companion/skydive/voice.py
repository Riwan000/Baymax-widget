"""Zero-dependency Windows push-to-talk speech recognition for Rafiq Skydive.

Uses Windows' built-in System.Speech.Recognition.SpeechRecognitionEngine via a
short-lived PowerShell subprocess (no new pip packages required). If speech
hardware is unavailable or cancelled, fails gracefully with an empty string.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from typing import Callable, Optional


_PS_DICTATION_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
try {
    $rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
    $rec.SetInputToDefaultAudioDevice()
    $res = $rec.Recognize([TimeSpan]::FromSeconds(8))
    if ($res -and $res.Text) {
        [Console]::Out.Write($res.Text.Trim())
    }
} finally {
    $rec.Dispose()
}
"""


class VoiceListener:
    """Asynchronous one-shot push-to-talk listener."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._listening = False

    def is_listening(self) -> bool:
        with self._lock:
            return self._listening

    def start_once(
        self,
        on_result: Callable[[str], None],
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Starts listening in a background thread; returns False if already active."""
        with self._lock:
            if self._listening:
                return False
            self._listening = True

        def _worker():
            try:
                if sys.platform != "win32":
                    on_result("")
                    return
                proc = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        _PS_DICTATION_SCRIPT,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                with self._lock:
                    self._proc = proc
                stdout, stderr = proc.communicate(timeout=12)
                text = (stdout or "").strip()
                if proc.returncode != 0 and not text and on_error is not None:
                    on_error((stderr or "Microphone unavailable").strip()[:160])
                else:
                    on_result(text)
            except Exception as exc:
                if on_error is not None:
                    on_error(str(exc))
            finally:
                with self._lock:
                    self._proc = None
                    self._listening = False

        threading.Thread(target=_worker, daemon=True, name="SkydiveVoice").start()
        return True

    def cancel(self) -> None:
        with self._lock:
            proc = self._proc
            self._listening = False
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
