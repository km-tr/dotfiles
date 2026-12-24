import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "dot_local/wrappers/executable_cargo"
# build は HOLD_BUILD の間だけ release ファイルができるまで居座り、run は release までプログラムとして動き続ける
# test と nextest は --no-run がコンパイル、それ以外がテスト実行で、後者は HOLD_TEST の間 release まで居座り testrun を残す
FAKE = """#!/bin/sh
trap 'exit 130' INT TERM
echo $$ > "$RELEASE.$1.pid"
[ -n "$MARK" ] && echo "$MARK" >> "$RELEASE.order"
if [ "$1" = test ] || [ "$1" = nextest ]; then
  case " $* " in
    *" --no-run "*) [ -n "$FAIL_BUILD" ] && exit 3 ;;
    *) touch "$RELEASE.testrun"; [ -n "$HOLD_TEST" ] && while [ ! -e "$RELEASE" ]; do sleep 0.05; done ;;
  esac
fi
[ "$1" = check ] && ps -o nice= -p $$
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
            "CARGO_GLOBAL_SLOTS_DIR": str(tmp / "slots"),
            "RELEASE": str(tmp / "release"),
            "HOLD_BUILD": "1",
            # このリポジトリ自体が ~/orca/workspaces 配下にあっても、直下 target/ のガードに掛からないようにする
            "HOME": str(tmp),
        }
        for name in ("CARGO_TARGET_DIR", "CARGO_BUILD_TARGET_DIR", "CARGO_ALLOW_WORKSPACE_TARGET_DIR",
                     "CARGO_GLOBAL_SLOT_HELD"):
            self.env.pop(name, None)
        self.procs = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        (self.tmp / "release").touch()
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
        subprocess.run(["rm", "-rf", str(self.tmp)])

    def start(self, *args, cwd=None, **env):
        proc = subprocess.Popen([str(WRAPPER), *args], env=self.env | env, text=True, cwd=cwd,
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

    def queued(self):
        return len(list((self.tmp / "slots/queue").glob("ticket-*")))

    def test_fifth_build_waits_until_a_default_slot_frees(self):
        procs = [self.start("build") for _ in range(4)]
        self.wait_for(lambda: self.slots_held() == 4)
        fifth = self.start("build")
        time.sleep(1)
        self.assertIsNone(fifth.poll())
        (self.tmp / "release").touch()
        out, err = fifth.communicate(timeout=5)
        self.assertIn("real:build", out)
        self.assertIn("上限 (4 本)", err)
        for proc in procs:
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertNotIn("待ちます", proc.stderr.read())

    def open_slot_files(self, proc):
        out = subprocess.run(["/usr/sbin/lsof", "-a", "-p", str(proc.pid), "-d", "0-255", "-Fn"],
                             text=True, capture_output=True).stdout
        # 1 件も拾えないときに、lsof の失敗と閉じ済みを取り違えないようにする
        self.assertIn("\nf0\n", out)
        return [Path(line).name for line in out.splitlines() if "/slot-" in line]

    def test_holder_keeps_only_its_own_slot_file_open(self):
        order = self.tmp / "release.order"
        first = self.start("build", MARK="first")
        self.wait_for(order.exists)
        second = self.start("build", MARK="second")
        self.wait_for(lambda: "second" in order.read_text())
        self.assertEqual(self.open_slot_files(first), ["slot-0.lock"])
        self.assertEqual(self.open_slot_files(second), ["slot-1.lock"])

    def test_no_slot_file_stays_open_when_the_locks_cannot_be_prepared(self):
        (self.tmp / "slots/slot-2.lock").mkdir(parents=True)
        build = self.start("build")
        self.wait_for((self.tmp / "release.build.pid").exists)
        self.assertEqual(self.open_slot_files(build), [])
        (self.tmp / "release").touch()
        _, err = build.communicate(timeout=5)
        self.assertIn("制限なしで実行します", err)

    def test_waiters_get_the_slot_in_arrival_order(self):
        self.start("build", CARGO_GLOBAL_SLOTS="1", MARK="holder")
        self.wait_for(lambda: self.slots_held() == 1)
        waiters = []
        for n in range(1, 5):
            waiters.append(self.start("build", CARGO_GLOBAL_SLOTS="1", MARK=str(n)))
            self.wait_for(lambda: self.queued() == n)
        (self.tmp / "release").touch()
        for waiter in waiters:
            self.assertEqual(waiter.wait(timeout=10), 0)
        self.assertEqual((self.tmp / "release.order").read_text().split(), ["holder", "1", "2", "3", "4"])

    def test_waiter_with_more_slots_takes_a_free_slot_ahead_of_a_one_slot_waiter(self):
        self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: self.slots_held() == 1)
        one_slot = self.start("build", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: self.queued() == 1)
        # 先頭が slot-0 だけを待っていても、既定の 4 本の待機者は空いている slot-1 以降を取れる
        out, _ = self.start("build", HOLD_BUILD="").communicate(timeout=5)
        self.assertIn("real:build", out)
        self.assertIsNone(one_slot.poll())

    def test_one_slot_waiter_does_not_overtake_an_earlier_waiter_for_the_same_slot(self):
        for _ in range(4):
            self.start("build")
        self.wait_for(lambda: self.slots_held() == 4)
        self.start("build", MARK="wide")
        self.wait_for(lambda: self.queued() == 1)
        narrow = self.start("build", CARGO_GLOBAL_SLOTS="1", MARK="narrow")
        self.wait_for(lambda: self.queued() == 2)
        (self.tmp / "release").touch()
        self.assertEqual(narrow.wait(timeout=5), 0)
        self.assertEqual((self.tmp / "release.order").read_text().split(), ["wide", "narrow"])

    def test_killed_head_waiter_does_not_block_the_next_one(self):
        self.start("build", CARGO_GLOBAL_SLOTS="1", MARK="holder")
        self.wait_for(lambda: self.slots_held() == 1)
        head = self.start("build", CARGO_GLOBAL_SLOTS="1", MARK="head")
        self.wait_for(lambda: self.queued() == 1)
        next_waiter = self.start("build", CARGO_GLOBAL_SLOTS="1", MARK="next")
        self.wait_for(lambda: self.queued() == 2)
        os.kill(head.pid, signal.SIGKILL)
        (self.tmp / "release").touch()
        self.assertEqual(next_waiter.wait(timeout=5), 0)
        self.assertEqual((self.tmp / "release.order").read_text().split(), ["holder", "next"])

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
        self.assertEqual(int(out.split()[0]), int(direct.stdout.split()[0]) + 5)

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

    def test_test_compiles_in_the_slot_and_runs_tests_after_freeing_it(self):
        for sub in ("test", "t"):
            out, _ = self.start(sub, "--lib", "foo", "--", "--nocapture", HOLD_BUILD="").communicate(timeout=5)
            self.assertEqual(out.splitlines(), [f"real:{sub} --lib foo --no-run", f"real:{sub} --lib foo -- --nocapture"])
        self.assertEqual(self.slots_held(), 0)

    def test_test_does_not_hold_the_slot_while_tests_run(self):
        run = self.start("test", HOLD_BUILD="", HOLD_TEST="1", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: (self.tmp / "release.testrun").exists())
        self.assertEqual(self.slots_held(), 0)
        (self.tmp / "release").touch()
        self.assertEqual(run.wait(timeout=5), 0)

    def test_test_runs_once_when_it_cannot_split_compile_and_run(self):
        for args in (("test", "--no-run", "--", "x"), ("test", "--doc"), ("test", "--help"), ("test", "-h"),
                     ("test", "--message-format=json"), ("test", "--message-format", "json")):
            out, _ = self.start(*args, HOLD_BUILD="").communicate(timeout=5)
            self.assertEqual(out.splitlines(), [f"real:{' '.join(args)}"])

    def test_nextest_run_compiles_in_the_slot_and_runs_tests_after_freeing_it(self):
        for args in (("nextest", "run"), ("nextest", "r"), ("nextest", "--color", "never", "run")):
            out, _ = self.start(*args, "-E", "test(a)", "foo", "--", "--nocapture", HOLD_BUILD="").communicate(timeout=5)
            self.assertEqual(out.splitlines(), [f"real:{' '.join(args)} -E test(a) foo --no-run",
                                                f"real:{' '.join(args)} -E test(a) foo -- --nocapture"])
        run = self.start("nextest", "run", HOLD_BUILD="", HOLD_TEST="1", CARGO_GLOBAL_SLOTS="1")
        self.wait_for(lambda: (self.tmp / "release.testrun").exists())
        self.assertEqual(self.slots_held(), 0)
        (self.tmp / "release").touch()
        self.assertEqual(run.wait(timeout=5), 0)

    def test_nextest_runs_once_when_it_cannot_split_compile_and_run(self):
        for args in (("nextest", "list"), ("nextest", "run", "--no-run"), ("nextest", "run", "--help"),
                     ("nextest", "run", "-h"), ("nextest", "--version"), ("nextest", "run", "--archive-file", "a.tar.zst"),
                     ("nextest", "run", "--cargo-message-format=json"), ("nextest", "run", "--message-format", "libtest-json"),
                     ("nextest", "run", "--no-fail-fast"), ("nextest", "run", "--max-fail", "1"),
                     ("nextest", "run", "--debugger", "gdb"), ("nextest", "run", "-R", "latest")):
            out, _ = self.start(*args, HOLD_BUILD="").communicate(timeout=5)
            self.assertEqual(out.splitlines(), [f"real:{' '.join(args)}"])

    def test_nextest_stops_with_the_exit_code_of_a_failed_compile(self):
        run = self.start("nextest", "run", "--", "x", FAIL_BUILD="1", HOLD_BUILD="")
        run.communicate(timeout=5)
        self.assertEqual(run.returncode, 3)
        self.assertFalse((self.tmp / "release.testrun").exists())

    def test_test_stops_with_the_exit_code_of_a_failed_compile(self):
        run = self.start("test", "--", "x", FAIL_BUILD="1", HOLD_BUILD="")
        run.communicate(timeout=5)
        self.assertEqual(run.returncode, 3)
        self.assertFalse((self.tmp / "release.testrun").exists())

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

    def run_in(self, cwd, *args, **env):
        cwd.mkdir(parents=True, exist_ok=True)
        proc = self.start(*args, cwd=cwd, HOLD_BUILD="", **env)
        out, err = proc.communicate(timeout=5)
        return proc.returncode, out, err

    def test_blocks_builds_that_would_leave_target_in_a_workspace(self):
        workspace = self.tmp / "orca/workspaces/repo/tree"
        (self.tmp / "release").touch()
        link = self.tmp / "link"
        link.symlink_to(workspace)
        for args, env in ((("build",), {}), (("+nightly", "check"), {}), (("run", "--", "--help"), {}),
                          (("run", "--", "--target-dir", "x"), {}), (("build",), {"CARGO_GLOBAL_SLOTS": "0"})):
            with self.subTest(args=args, env=env):
                code, out, err = self.run_in(workspace, *args, **env)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("cargo-output", err)
        self.assertEqual(self.run_in(link, "build")[0], 2)

    def test_allows_workspace_builds_that_do_not_leave_target_or_opt_in(self):
        workspace = self.tmp / "orca/workspaces/repo/tree"
        for args, env in ((("build",), {"CARGO_TARGET_DIR": "/x"}), (("build",), {"CARGO_BUILD_TARGET_DIR": "/x"}),
                          (("build", "--target-dir", "/x"), {}), (("build", "--target-dir=/x"), {}),
                          (("build",), {"CARGO_ALLOW_WORKSPACE_TARGET_DIR": "1"}),
                          (("build",), {"CARGO_GLOBAL_SLOT_HELD": "1"}),
                          (("fmt",), {}), (("metadata",), {}), (("--version",), {}),
                          (("build", "--help"), {}), (("build", "-h"), {}), (("nextest", "--version"), {}),
                          (("nextest", "-V"), {})):
            with self.subTest(args=args, env=env):
                code, out, err = self.run_in(workspace, *args, **env)
                self.assertEqual(code, 0, err)
                self.assertIn(f"real:{' '.join(args)}", out)

    def test_allows_builds_outside_workspaces(self):
        for name in ("elsewhere", "orca/workspaces-old/repo"):
            with self.subTest(name=name):
                code, out, err = self.run_in(self.tmp / name, "build")
                self.assertEqual(code, 0, err)
                self.assertIn("real:build", out)


if __name__ == "__main__":
    unittest.main()
