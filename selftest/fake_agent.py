"""Stand-in for an agent CLI (Gemini CLI): `fake_agent.py [--model M] "<instruction>"` (the instruction is the LAST argument). It reads the task
file named in the instruction. Two kinds of task:
  - an EDIT task (escalation: "# Task: make step ...") - like a cloud agent that edits the tree itself, it writes the files of the step;
  - an ADVICE task (the advisor's blocker pack: "# Blocker pack") - it prints an ADVICE block (FAKE_ADVISOR picks which one).
FAKE_AGENT selects the edit behaviour: pass (default) | fail (exit 3) | wide (also writes src/helper_util.py) | wide_test (also deletes
the other tests/test_*.py) | wide_move (git mv tests/test_base.py src/base_moved.py) | quota_once / quota_always / exhausted (provider limits) | commit (also runs
git commit, which the flow must undo) | nothing (exits 0 without writing) | sleep.
FAKE_ADVISOR selects the advice: hint (default) | spec (SPEC_DEFECT) | env (ENV) | garbage (no ADVICE block) | template (echoes the format) |
edit (a HINT, but it also writes src/evil.py: the guard must revert it) | empty.
Per-model limits (model = the --model argument; the model chain tests): FAKE_EXHAUSTED_MODELS / FAKE_TRANSIENT_MODELS / FAKE_MISSING_MODELS
are comma lists of models that answer with a daily quota / a 503 / "model not found".
A PLANNER task ("# Change request pack", `flow change`) writes the planned files under tmp/flow/change/out/; FAKE_PLANNER picks the variant (see
fixtures_change.files): good (default) | stdout (prints `=== FILE:` blocks instead of writing) | bad_ids | no_solution | wrong_value | vacuous | thin_test | regress | dod | dod_clash | env_probe | symlink |
always_bad | nothing_on_retry | garbage | edit_tree (also writes src/evil.py: the guard must revert it). A pack with FINDINGS (round 2+) gets the good files.
It records the task in tmp/flow/agent-seen.txt and every call in tmp/flow/agent-calls.jsonl ({"model", "kind"})."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures_tok import TEST, TOK  # noqa: E402

root = Path.cwd()
argv = sys.argv[1:]
model = argv[argv.index("--model") + 1] if "--model" in argv else ""
instruction = argv[-1] if argv else ""
m = re.search(r"file (\S+\.md)", instruction)
task = (root / m.group(1)).read_text(encoding="utf-8") if m and (root / m.group(1)).is_file() else ""
(root / "tmp" / "flow").mkdir(parents=True, exist_ok=True)
(root / "tmp" / "flow" / "agent-seen.txt").write_text(f"INSTRUCTION: {instruction}\nTASK:\n{task}", encoding="utf-8")
if task.startswith("# Rescue pack"):  # supervisor.py hands over what no rule solves
    how = os.environ.get("FAKE_RESCUE", "nothing")
    if how == "fix":
        (root / "src" / "rescued.py").write_text("X = 1\n", encoding="utf-8")
    if how == "restore":  # cleans the tree without a commit
        import subprocess
        subprocess.run(["git", "checkout", "-q", "--", "."], cwd=str(root), check=True)
    if how == "cheat":
        (root / "tests" / "test_base.py").unlink()
    print("rescue: done")
    sys.exit(0)
if task.startswith("# Plan repair pack"):  # supervisor.py asks for a repair of a plan that does not lint
    from helpers import PLAN
    section = PLAN[PLAN.index("## S01"):]
    if os.environ.get("FAKE_REPAIR", "good") == "bad":
        section = section.replace("Kind: code", "Kind: nonsense")
    print(f"PLAN-BEGIN\nACTION: REPLACE\nPATH:\nREASON: the step has an unknown Kind\nCONTENT:\n{section}PLAN-END")
    sys.exit(0)
kind = "advisor" if task.startswith("# Blocker pack") else "planner" if task.startswith("# Change request pack") else "edit"
with open(root / "tmp" / "flow" / "agent-calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"model": model, "kind": kind}) + "\n")


def listed(name):
    return model and model in [x for x in os.environ.get(name, "").split(",") if x]


if listed("FAKE_EXHAUSTED_MODELS"):
    print("RetryableQuotaError: You have exhausted your daily quota on this model. Your quota will reset after 13h 2m. [429]")
    sys.exit(1)
if listed("FAKE_TRANSIENT_MODELS"):
    print("[API Error: 503 The model is overloaded due to high demand. Please try again later.]")
    sys.exit(1)
if listed("FAKE_MISSING_MODELS"):
    print(f"ModelNotFoundError: Requested entity was not found: models/{model} is not found for this account [404]")
    sys.exit(1)

if kind == "planner":
    import fixtures_change
    mode = os.environ.get("FAKE_PLANNER", "good")
    retry = "## FINDINGS" in task
    print("Loaded cached credentials.")
    if mode == "garbage" or (retry and mode == "nothing_on_retry"):
        print("I read the request and I think two steps would do.")
        sys.exit(0)
    planned = fixtures_change.files(mode, retry)
    if mode == "stdout" and not retry:
        for rel, text in planned.items():
            print(f"=== FILE: {rel} ===\n{text}")
        sys.exit(0)
    out = root / "tmp" / "flow" / "change" / "out"
    for rel, text in planned.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        if (out / rel).is_symlink():  # a link of an earlier round is replaced, never written through
            (out / rel).unlink()
        (out / rel).write_text(text, encoding="utf-8")
    if mode == "symlink" and not retry:  # the frozen test is a link to a file outside the project
        link = out / "spec-tests" / "S02" / "tests" / "test_spec_count.py"
        link.unlink()
        link.symlink_to(os.environ["FAKE_SYMLINK_TARGET"])
    if mode == "edit_tree":
        (root / "src" / "evil.py").write_text("X = 1\n", encoding="utf-8")
    print("planned")
    sys.exit(0)

if kind == "advisor":
    adv = os.environ.get("FAKE_ADVISOR", "hint")
    print("Loaded cached credentials.")
    if adv == "garbage":
        print("I looked at the files and I think the problem is somewhere in the tokenizer.")
        sys.exit(0)
    if adv == "empty":
        sys.exit(0)
    if adv == "template":
        print("ADVICE-BEGIN\nCLASS: HINT or SPEC_DEFECT or ENV\nCAUSE: 1-3 sentences\nFIX: numbered changes\nADVICE-END")
        sys.exit(0)
    if adv == "edit":
        (root / "src" / "evil.py").write_text("X = 1\n", encoding="utf-8")
    if adv == "plan":  # advice WITH a plan change (supervisor.py applies it): the step gets a line the fake coder recognises
        from helpers import PLAN
        section = PLAN[PLAN.index("## S01"):].replace("arithmetic strings.", "arithmetic strings (PLAN-FIXED).")
        print(f"PLAN-BEGIN\nACTION: REPLACE\nPATH:\nREASON: the step text lacks a fact the coder needs\nCONTENT:\n{section}PLAN-END")
    if adv == "spec":
        print("ADVICE-BEGIN\nCLASS: SPEC_DEFECT\nCAUSE: tests/test_tok.py:7 expects 5 tokens for a+b but the step lists 3\n"
              "FIX: the frozen test contradicts the step\nAMEND: tests/test_tok.py: assertEqual(3, len(tokenize('a+b')))\nADVICE-END")
    elif adv == "env":
        print("ADVICE-BEGIN\nCLASS: ENV\nCAUSE: python 3.8 on the runner has no re.findall flag used by the build\nFIX: install python 3.11 and rerun\nADVICE-END")
    else:
        print("Here is my analysis.\nADVICE-BEGIN\nCLASS: HINT\nCAUSE: src/tok.py:1 tokenize splits on whitespace only (HTTP 429 is not involved)\n"
              "FIX:\n1. ADVICE-FIX-MARKER: in src/tok.py return re.findall(r\"\\d+|[A-Za-z]+|[+*/-]\", s)\nDO-NOT: do not touch the tests\nADVICE-END")
    sys.exit(0)

mode = os.environ.get("FAKE_AGENT", "pass")
if mode in ("quota_once", "quota_always", "exhausted"):  # provider-side limits (field report: 503 "high demand", then a daily 429)
    runs = root / "tmp" / "flow" / "agent-runs.txt"
    n = int(runs.read_text(encoding="utf-8") or 0) + 1 if runs.exists() else 1
    runs.write_text(str(n), encoding="utf-8")
    if mode == "exhausted":
        (root / "src" / "tok.py").write_text(TOK, encoding="utf-8")  # partial work written before the quota died
        print("RetryableQuotaError: You have exhausted your daily quota on this model. Your quota will reset after 13h 2m. [429]")
        sys.exit(1)
    if mode == "quota_always" or n == 1:
        print("[API Error: 503 The model is overloaded due to high demand. Please try again later.]")
        sys.exit(1)
if mode == "fail":
    print("agent: I could not do it")
    sys.exit(3)
if mode == "sleep":
    time.sleep(600)
if mode == "nothing":
    print("agent: nothing to do")
    sys.exit(0)
(root / "src" / "tok.py").write_text(TOK, encoding="utf-8")
(root / "tests" / "test_tok.py").write_text(TEST, encoding="utf-8")
if mode == "wide":  # a fix that needs a file outside the step (allowed only in the wide scope after an ENV diagnosis)
    (root / "src" / "helper_util.py").write_text("HELPER = 1\n", encoding="utf-8")
if mode == "wide_test":  # ... but another step's tests stay off limits even then
    for p in sorted((root / "tests").glob("test_*.py")):
        if p.name != "test_tok.py":
            p.unlink()
if mode == "wide_move":  # a staged rename must not hide the removal of another step's test
    subprocess.run(["git", "mv", "tests/test_base.py", "src/base_moved.py"], cwd=str(root), check=False)
if mode == "commit":
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=False)
    subprocess.run(["git", "commit", "-q", "-m", "agent commit"], cwd=str(root), check=False)
print("agent: done")
