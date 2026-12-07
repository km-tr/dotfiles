import os
import select
import signal
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[1] / "dot_local/wrappers/executable_xcodebuild"
FAKE = """#!/usr/bin/python3
import fcntl
import signal
import sys
from pathlib import Path

if {"HOLD=1", "FAIL=1"}.intersection(sys.argv):
    lock = (Path.home() / "fake-build.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
print("started", flush=True)
if "HOLD=1" in sys.argv:
    signal.pause()
sys.exit(3 if "FAIL=1" in sys.argv else 0)
"""


class XcodebuildWrapperTest(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        tmp = Path(self.resources.enter_context(tempfile.TemporaryDirectory()))
        fake = tmp / "xcodebuild"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.env = os.environ | {"HOME": str(tmp), "PATH": f"{tmp}:{os.environ['PATH']}"}

    def start(self, *args, close_stdin=False):
        command = [str(WRAPPER), *args]
        if close_stdin:
            command = ["/bin/sh", "-c", 'exec 0<&-; exec "$@"', "sh", *command]
        proc = subprocess.Popen(command, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=5)

        self.resources.callback(cleanup)
        return proc

    def read_line(self, stream):
        self.assertTrue(select.select([stream], [], [], 5)[0], "出力を待ってタイムアウト")
        return stream.readline()

    def test_builds_wait_and_resume_after_failure_and_interruptions(self):
        for interruption in (None, signal.SIGINT, signal.SIGKILL):
            with self.subTest(interruption=interruption):
                holder = self.start("-scheme", "App", "build", "HOLD=1", close_stdin=True)
                self.assertEqual(self.read_line(holder.stdout), b"started\n")
                waiter = self.start("-workspace", "App.xcworkspace", "-scheme", "App", "-destination",
                                    "generic/platform=iOS Simulator", "FAIL=1")
                self.assertIn("待ちます".encode(), self.read_line(waiter.stderr))
                self.assertFalse(select.select([waiter.stdout], [], [], 0)[0])

                for args in (("-version",), ("-showBuildSettings", "-scheme", "App"),
                             ("-sdk", "macosx", "build"),
                             ("-destination", "generic/platform=macOS", "build")):
                    self.assertEqual(self.start(*args).wait(timeout=5), 0)

                if interruption is None:
                    waiter.send_signal(signal.SIGINT)
                    self.assertEqual(waiter.wait(timeout=5), 130)
                    waiter = self.start("-scheme", "App", "archive", "FAIL=1")
                    self.assertIn("待ちます".encode(), self.read_line(waiter.stderr))
                holder.send_signal(interruption or signal.SIGTERM)
                holder.wait(timeout=5)
                self.assertEqual(self.read_line(waiter.stdout), b"started\n")
                self.assertEqual(waiter.wait(timeout=5), 3)
                self.assertEqual(self.start("-scheme", "App", "build").wait(timeout=5), 0)


if __name__ == "__main__":
    unittest.main()
