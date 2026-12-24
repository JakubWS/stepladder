"""Worker stand-in for the retry_from tests. Records what it SAW in the tree when it started (tmp/flow/<step>-kept-seen-<attempt>.txt) and
the note it was given (<step>-kept-note-<attempt>.txt). Attempt 1 writes a broken tok.py (SyntaxError) and the tests; later attempts repair it."""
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
tmp = root / "tmp" / "flow"
tmp.mkdir(parents=True, exist_ok=True)
(tmp / f"{sid}-kept-seen-{attempt}.txt").write_text(
    f"tok_exists={(root / 'src' / 'tok.py').exists()}\ntest_exists={(root / 'tests' / 'test_tok.py').exists()}\n", encoding="utf-8")
(tmp / f"{sid}-kept-note-{attempt}.txt").write_text(note, encoding="utf-8")
(root / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
(root / "src" / "tok.py").write_text("def tokenize(s:\n" if attempt == 1 else TOK, encoding="utf-8")
print(f"RUNNER: PASS step={sid} turns=1 fake worker")
sys.exit(0)
