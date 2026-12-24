"""Fake worker for the autopilot self-test. FAKE_MODE=pass writes a correct step; FAKE_MODE=fail writes junk and fails."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures_tok import FLAKY_TEST, SUSPECT_TEST, TAMPERED_TEST, TEST, TOK  # noqa: E402

sid = sys.argv[1] if len(sys.argv) > 1 else "?"
root = Path.cwd()
mode = os.environ.get("FAKE_MODE", "pass")
if mode == "sleep":  # a worker that never finishes (hang / signal / stall tests)
    import time
    time.sleep(600)
    sys.exit(1)
if mode == "suicide":  # the autopilot is SIGKILLed while this worker runs; a survivor leaves a marker after FAKE_ORPHAN_SEC
    import signal
    import time
    os.kill(os.getppid(), signal.SIGKILL)
    time.sleep(float(os.environ.get("FAKE_ORPHAN_SEC", "3")))
    (root / "tmp" / "flow" / "orphan_alive.txt").write_text("the worker outlived the autopilot", encoding="utf-8")
    sys.exit(1)
if mode == "crashdir":  # makes the autopilot's own bookkeeping fail with an uncaught IsADirectoryError
    (root / "tmp" / "flow" / f"{sid}-attempt1.log").mkdir(parents=True, exist_ok=True)
    print(f"RUNNER: PASS step={sid} turns=1 fake worker")
    sys.exit(0)
if mode in ("spec", "spec_tamper"):  # spec tests are installed by the autopilot; the worker only writes the implementation
    (root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
    if mode == "spec_tamper":
        (root / "tests" / "test_spec_tok.py").write_text(TAMPERED_TEST, encoding="utf-8")
    print(f"RUNNER: PASS step={sid} turns=1 fake worker")
    sys.exit(0)
if mode == "suspect":
    (root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
    (root / "tests" / "test_tok.py").write_text(SUSPECT_TEST, encoding="utf-8")
    print(f"RUNNER: PASS step={sid} turns=1 fake worker")
    sys.exit(0)
if mode == "ignored":  # a source file that git ignores: invisible to the Files gate, but the code may depend on it
    (root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
    (root / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
    (root / "src" / "dep_hidden.py").write_text("X = 1\n", encoding="utf-8")
    print(f"RUNNER: PASS step={sid} turns=1 fake worker")
    sys.exit(0)
if mode in ("pass", "flaky"):
    (root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
    (root / "tests" / "test_tok.py").write_text(FLAKY_TEST if mode == "flaky" else TEST, encoding="utf-8")
    print(f"RUNNER: PASS step={sid} turns=1 fake worker")
    sys.exit(0)
(root / "src" / "junk.py").write_text("x = 1\n", encoding="utf-8")
print(f"RUNNER: FAIL step={sid} turns=1 fake failure")
sys.exit(1)
