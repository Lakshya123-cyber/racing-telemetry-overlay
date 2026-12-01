import base64
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from speech import Speech, SCRIPT


@unittest.skipUnless(sys.platform == "win32", "Windows speech")
class SpeechTests(unittest.TestCase):
    def test_windows_voice_renders_to_memory_without_speaker_output(self):
        script = SCRIPT.replace("$speaking = $false\n", "$speaking = $false\n$voiceBuffer = New-Object -ComObject SAPI.SpMemoryStream\n$speaker.AudioOutputStream = $voiceBuffer\n", 1)
        script = script.replace("$message.text, 19", "$message.text, 18")
        script += "\n[Console]::WriteLine($voiceBuffer.GetData().Length)\n"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                input='{"command":"speak","text":"Voice coaching is ready.","volume":45}\n{"command":"quit"}\n',
                                capture_output=True, text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(int(result.stdout.strip()), 1000)

    def test_helper_initializes_and_exits_without_playing_audio(self):
        encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                input='{"command":"quit"}\n', capture_output=True,
                                text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_lazy_hidden_helper_commands_and_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            speech = Speech(Path(directory) / "voice.log")
            process = MagicMock()
            process.poll.return_value = None
            with patch("speech.subprocess.Popen", return_value=process) as popen:
                speech.cancel()
                popen.assert_not_called()
                self.assertTrue(speech.speak('A "quoted" cue', 40))
                self.assertEqual(popen.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
                self.assertIn('"volume": 40', process.stdin.write.call_args.args[0])
                speech.cancel()
                self.assertIn('"cancel"', process.stdin.write.call_args.args[0])
                speech.close()
                self.assertTrue(process.stdin.close.called)
                self.assertTrue(process.wait.called)
