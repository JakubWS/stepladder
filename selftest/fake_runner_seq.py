"""Worker stand-in for retry tests: attempts before FAKE_PASS_ON fail (junk file, like fake_runner 'fail'), later ones pass.
It stores the note it was given (--note FILE) in tmp/flow/<step>-note-seen-<attempt>.txt so tests can see what each attempt was told."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures_tok import TEST, TOK  # noqa: E402

sid = sys.argv[1] if len(sys.argv) > 1 else "?"
root = Path.cwd()
attempt = int(os.environ.get("FLOW_ATTEMPT", "1"))
note = ""
if "--note" in sys.argv:
    p = Path(sys.argv[sys.argv.index("--note") + 1])
    note = p.read_text(encoding="utf-8") if p.is_file() else ""
role = sys.argv[sys.argv.index("--role") + 1] if "--role" in sys.argv else "worker"
(root / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
(root / "tmp" / "flow" / f"{sid}-note-seen-{attempt}.txt").write_text(f"role={role}\n{note}", encoding="utf-8")
if attempt < int(os.environ.get("FAKE_PASS_ON", "2")):
    (root / "src" / "junk.py").write_text("x = 1\n", encoding="utf-8")
    print(f"RUNNER: FAIL step={sid} turns=1 fake failure {attempt}")
    sys.exit(1)
(root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
(root / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
sys.exit(0)
