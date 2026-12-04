import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "dot_local/wrappers/executable_cargo"
# build は HOLD_BUILD の間だけ release ファイルができるまで居座り、run は release までプログラムとして動き続ける
FAKE = """#!/bin/sh
trap 'exit 130' INT TERM
echo $$ > "$RELEASE.$1.pid"
[ "$1" = check ] && ps -o pri= -p $$
[ "$1" = build ] && [ -n "$FAIL_BUILD" ] && exit 3
[ "$1" = build ] && [ -n "$HOLD_BUILD" ] && while [ ! -e "$RELEASE" ]; do sleep 0.05; done
[ "$1" = run ] && while [ ! -e "$RELEASE" ]; do sleep 0.05; done
echo "real:$*"
"""


class CargoWrapperTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.tmp = tmp
        (tmp / "bin").mkdir()
        fake = tmp / "bin/cargo"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.env = os.environ | {
            "PATH": f"{WRAPPER.parent}:{tmp / 'bin'}:{os.environ['PATH']}",
            "CARGO_GLOBAL_SLOTS": "2",
            "CARGO_GLOBAL_SLOTS_DIR": str(tmp / "slots"),
            "RELEASE": str(tmp / "release"),
            "HOLD_BUILD": "1",
        }
        self.procs = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        (self.tmp / "release").touch()
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
        subprocess.run(["rm", "-rf", str(self.tmp)])

    def start(self, *args, **env):
        proc = subprocess.Popen([str(WRAPPER), *args], env=self.env | env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(proc)
        return proc

    def wait_for(self, condition, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("条件が満たされませんでした")

    def slots_held(self):
        # 別プロセスから同じ flock を取れるか試して、塞がっている枠を数える
        import fcntl
        held = 0
        for path in (self.tmp / "slots").glob("slot-*.lock"):
            fd = os.open(path, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held += 1
            finally:
                os.close(fd)
        return held

    def test_third_build_waits_until_a_slot_frees(self):
        first, second = self.start("build"), self.start("build")
        self.wait_for(lambda: self.slots_held() == 2)
        third = self.start("build")
        time.sleep(1)
        self.assertIsNone(third.poll())
        (self.tmp / "release").touch()
        out, err = third.communicate(timeout=5)
        self.assertIn("real:build", out)
        self.assertIn("待ちます", err)
        for proc in (first, second):
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertNotIn("待ちます", proc.stderr.read())

    def test_killing_the_holder_frees_the_slot(self):
        holder = self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: self.slots_held() == 1)
        waiter = self.start("build", CARGO_GLOBAL_SLOTS="1")
        time.sleep(0.5)
        self.assertIsNone(waiter.poll())
        os.kill(holder.pid, signal.SIGKILL)
        (self.tmp / "release").touch()
        out, _ = waiter.communicate(timeout=5)
        self.assertIn("real:build", out)

    def test_heavy_builds_run_at_lower_priority(self):
        out, _ = self.start("check").communicate(timeout=5)
        direct = subprocess.run([str(self.tmp / "bin/cargo"), "check"], env=self.env, text=True, capture_output=True)
        self.assertLess(int(out.split()[0]), int(direct.stdout.split()[0]))

    def test_run_frees_the_slot_while_the_program_runs(self):
        run = self.start("run", "--bin", "x", "--", "--flag", HOLD_BUILD="", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: (self.tmp / "release.run.pid").exists())
        self.assertEqual(self.slots_held(), 0)
        # 動き続ける run の間も、別の build が枠を取れる
        other = self.start("build", HOLD_BUILD="", CARGO_GLOBAL_SLOTS="1")
        self.assertIn("real:build", other.communicate(timeout=5)[0])
        (self.tmp / "release").touch()
        out, _ = run.communicate(timeout=5)
        self.assertEqual(out.splitlines(), ["real:build --bin x", "real:run --bin x -- --flag"])

    def test_run_stops_with_the_exit_code_of_a_failed_build(self):
        run = self.start("run", FAIL_BUILD="1", HOLD_BUILD="")
        out, _ = run.communicate(timeout=5)
        self.assertEqual(run.returncode, 3)
        self.assertFalse((self.tmp / "release.run.pid").exists())

    def test_ctrl_c_stops_the_child_and_exits_130_without_traceback(self):
        build = self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: (self.tmp / "release.build.pid").exists())
        pid = int((self.tmp / "release.build.pid").read_text())
        os.kill(build.pid, signal.SIGINT)
        _, err = build.communicate(timeout=5)
        self.assertEqual(build.returncode, 130)
        self.assertNotIn("Traceback", err)
        self.wait_for(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0)

    def test_killing_the_wrapper_stops_cargo_and_frees_the_slot(self):
        build = self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: (self.tmp / "release.build.pid").exists())
        pid = int((self.tmp / "release.build.pid").read_text())
        os.kill(build.pid, signal.SIGKILL)
        self.wait_for(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0)
        self.wait_for(lambda: self.slots_held() == 0)

    def test_ctrl_c_while_waiting_for_a_slot_exits_130_without_traceback(self):
        self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: self.slots_held() == 1)
        waiter = self.start("build", CARGO_GLOBAL_SLOTS="1")
        time.sleep(0.7)
        os.kill(waiter.pid, signal.SIGINT)
        _, err = waiter.communicate(timeout=5)
        self.assertEqual(waiter.returncode, 130)
        self.assertNotIn("Traceback", err)

    def test_light_subcommands_and_nested_calls_do_not_wait(self):
        self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: self.slots_held() == 1)
        for args, env in ((("--version",), {}), (("+nightly", "metadata"), {}), (("fmt",), {}),
                          (("build",), {"CARGO_GLOBAL_SLOT_HELD": "1"})):
            if env:
                (self.tmp / "release").touch()  # 内側の build は本物の cargo まで素通しになる
            proc = self.start(*args, CARGO_GLOBAL_SLOTS="1", **env)
            out, _ = proc.communicate(timeout=2)
            self.assertIn(f"real:{' '.join(args)}", out)

    def test_finds_cargo_in_known_places_when_path_has_none(self):
        home = self.tmp / "home"
        (home / ".cargo/bin").mkdir(parents=True)
        (self.tmp / "bin/cargo").rename(home / ".cargo/bin/cargo")
        env = {"PATH": f"{WRAPPER.parent}:/usr/bin:/bin", "HOME": str(home), "HOLD_BUILD": ""}
        out, _ = self.start("--version", **env).communicate(timeout=5)
        self.assertIn("real:--version", out)
        # mise があれば mise の cargo を優先する
        mise = self.tmp / "mise-bin/mise"
        mise.parent.mkdir()
        mise.write_text(f'#!/bin/sh\necho "{self.tmp}/via-mise"\n')
        mise.chmod(0o755)
        (self.tmp / "via-mise").write_text('#!/bin/sh\necho mise:$*\n')
        (self.tmp / "via-mise").chmod(0o755)
        out, _ = self.start("--version", **env | {"PATH": f"{env['PATH']}:{mise.parent}"}).communicate(timeout=5)
        self.assertIn("mise:--version", out)

    def test_fails_when_cargo_is_nowhere(self):
        env = {"PATH": f"{WRAPPER.parent}:/usr/bin:/bin", "HOME": str(self.tmp / "empty")}
        proc = self.start("--version", **env)
        _, err = proc.communicate(timeout=5)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("本物の cargo が見つかりません", err)


if __name__ == "__main__":
    unittest.main()
