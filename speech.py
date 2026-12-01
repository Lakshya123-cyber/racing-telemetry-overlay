"""Offline Windows speech in a hidden helper; never block the telemetry loop."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys


SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
$speaker = New-Object -ComObject SAPI.SpVoice
$speaking = $false
try {
    while ($null -ne ($line = [Console]::ReadLine())) {
        $message = ConvertFrom-Json -InputObject $line
        if ($message.command -eq 'quit') { break }
        if ($speaking) { [void]$speaker.Speak('', 2); $speaking = $false }
        if ($message.command -eq 'speak') {
            $speaker.Volume = [Math]::Max(0, [Math]::Min(100, [int]$message.volume))
            $speaker.Rate = 0
            # Async (1), purge old speech (2), and treat the cue as plain text (16).
            [void]$speaker.Speak([string]$message.text, 19)
            $speaking = $true
        }
    }
} finally {
    if ($speaking) { [void]$speaker.Speak('', 2) }
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($speaker)
}
"""


class Speech:
    def __init__(self, log_path):
        self.log_path = Path(log_path)
        self.process = None
        self.log = None
        self.error = None

    def _start(self):
        if self.error:
            return False
        if self.process is not None:
            if self.process.poll() is None:
                return True
            self.error = "Windows speech stopped. On-screen coaching remains available."
            return False
        if sys.platform != "win32":
            self.error = "Voice coaching requires Windows speech."
            return False
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.log = self.log_path.open("ab")
            executable = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
            self.process = subprocess.Popen(
                [str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.log,
                text=True, encoding="utf-8", bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW)
            return True
        except OSError as exc:
            self.error = f"Voice unavailable: {exc}"
            self.close()
            return False

    def _send(self, message):
        try:
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            return True
        except (OSError, ValueError):
            self.error = "Windows speech is unavailable. On-screen coaching remains available."
            return False

    def speak(self, text, volume=45):
        return self._start() and self._send({"command": "speak", "text": text[:180], "volume": volume})

    def cancel(self):
        if self.process is not None and self.process.poll() is None:
            self._send({"command": "cancel"})

    def check(self):
        if self.process is not None and self.process.poll() is not None and not self.error:
            self.error = "Windows speech stopped. Check sessions/voice.log and the Windows audio output. On-screen coaching remains available."
        return self.error

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                self._send({"command": "quit"})
            if self.process.stdin:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=2)
            self.process = None
        if self.log:
            self.log.close()
            self.log = None
