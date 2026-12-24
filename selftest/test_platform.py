"""Platform-sensitive primitives (run this FIRST on Windows): process-tree kill, pid check, lock, EOL/BOM, wrappers.

NOTE: written but not yet executed on Windows (see todo.md).
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from flowlib import proc  # noqa: E402
from flowlib.check import _subst  # noqa: E402
from flowlib.config import Cfg  # noqa: E402
from flowlib.util import file_style, write_bytes_text  # noqa: E402


class ProcTests(unittest.TestCase):
    def test_timeout_kills_the_whole_tree(self):
        child = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); time.sleep(60)"
        t0 = time.time()
        code, out = proc.run([sys.executable, "-c", child], tempfile.gettempdir(), timeout=3)
        self.assertEqual(124, code)
        self.assertIn("TIMEOUT", out)
        self.assertLess(time.time() - t0, 40)

    def test_missing_executable(self):
        code, _ = proc.run(["definitely-not-a-real-exe-xyz"], tempfile.gettempdir(), timeout=5)
        self.assertEqual(127, code)

    def test_pid_alive(self):
        self.assertTrue(proc.pid_alive(os.getpid()))
        self.assertFalse(proc.pid_alive(99999999))

    def test_lock_busy_and_stale(self):
        d = Path(tempfile.mkdtemp())
        lock = d / "x.lock"
        lock.write_text(f"{os.getpid()} {int(time.time())}\n")
        with self.assertRaises(proc.LockBusy):
            with proc.FileLock(lock, wait=0):
                pass
        lock.write_text("99999999 1\n")
        with proc.FileLock(lock, wait=0):
            self.assertTrue(lock.exists())
        self.assertFalse(lock.exists())

    def test_secret_env_is_scrubbed(self):
        os.environ["MY_API_KEY"] = "x"
        self.assertNotIn("MY_API_KEY", proc.make_env(drop_secrets=True))
        self.assertIn("MY_API_KEY", proc.make_env())


class FilesAndWrappers(unittest.TestCase):
    def test_eol_bom_rules(self):
        rules = {"*.ps1": "crlf+bom", "*.bat": "crlf"}
        self.assertEqual(("\r\n", True), file_style(rules, "tools/a.ps1"))
        self.assertEqual(("\n", False), file_style(rules, "src/a.py"))
        self.assertEqual(("\r\n", False), file_style(rules, "x.py", existing=b"a\r\nb\r\n"))
        d = Path(tempfile.mkdtemp())
        write_bytes_text(d / "a.ps1", "a\nb\n", "\r\n", True)
        self.assertEqual(b"\xef\xbb\xbfa\r\nb\r\n", (d / "a.ps1").read_bytes())

    def test_wrapper_resolution(self):
        d = Path(tempfile.mkdtemp())
        (d / "AGENT").mkdir()
        (d / "gradlew").write_text("")
        (d / "gradlew.bat").write_text("")
        cfg = Cfg(d)
        got = _subst(cfg, "{gradlew}", d / "j")
        self.assertTrue(got.endswith("gradlew.bat" if os.name == "nt" else "gradlew"), got)
        self.assertEqual("gradle", _subst(Cfg(Path(tempfile.mkdtemp())), "{gradlew}", Path(".")))


if __name__ == "__main__":
    unittest.main()
