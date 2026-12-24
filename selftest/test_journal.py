"""2.9.0: the flow-issues journal (ONE file with every problem of a run), advisory circuit breakers, the plan-time check of frozen spec tests
against the runner gate, and publishing to ./RELEASE/<name>-<version>/."""
import os
import sys
import unittest
from types import SimpleNamespace

from helpers import TEMPLATE, flow, make_project, sh
from test_supervision import Breakers, FlowlibIn, multi_project


def journal(proj):
    p = proj / "tmp" / "flow" / "flow-issues.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


class Journal(unittest.TestCase):
    def test_issue_creates_the_file_with_a_header(self):
        proj = make_project()
        r = flow(proj, "issue", "start blocked", "--kind", "init", "--step", "S01", "--cause", "dirty tree", "--fix", "commit")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        text = journal(proj)
        self.assertTrue(text.startswith("# Flow issues journal"))
        self.assertIn("stack: python-unittest", text)
        self.assertIn("| INIT | S01", text)
        self.assertIn("- cause: dirty tree", text)
        self.assertIn("- fix: commit", text)

    def test_credentials_inside_a_url_are_redacted_in_process(self):
        proj = make_project()
        url = "https://" + "someone" + ":" + "s3cr3t" + "@" + "example.invalid/x"  # built at run time: never a literal, never in an argv
        with FlowlibIn(proj):
            from flowlib import journal as j
            from flowlib.config import Cfg
            j.log(Cfg(proj), "NOTE", "remote said " + url, fix="use " + url)
        text = journal(proj)
        self.assertNotIn("s3cr3t", text)
        self.assertIn("https://***@example.invalid/x", text)

    def test_name_value_secrets_and_bearer_tokens_are_redacted_too(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import journal as j
            from flowlib.config import Cfg
            j.log(Cfg(proj), "NOTE", "retry with api_key=ABC123 then token=XYZ789 Authorization: Bearer abcdefgh12345678 and password=hunter2")
        text = journal(proj)
        for secret in ("ABC123", "XYZ789", "abcdefgh12345678", "hunter2"):
            self.assertNotIn(secret, text)

    def test_a_body_line_that_looks_like_a_heading_cannot_break_the_summary(self):
        proj = make_project()
        (proj / "tmp" / "flow" / "flow-issues.md").unlink()
        flow(proj, "issue", "first line\n### fake heading without pipes\nlast", "--step", "S01\n|x")
        r = flow(proj, "issues", "--tail", "0")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("1 entries", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_export_to_a_bad_path_is_a_verdict_not_a_traceback(self):
        proj = make_project()
        flow(proj, "issue", "x")
        r = flow(proj, "issues", "--export", str(proj / "no" / "such" / "dir" / "f.md"))
        self.assertEqual(1, r.returncode)
        self.assertIn("ISSUES: FAIL", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_bad_kind_is_refused(self):
        proj = make_project()
        self.assertEqual(1, flow(proj, "issue", "x", "--kind", "not valid").returncode)

    def test_changing_commands_are_journaled_with_their_exit_code_and_read_only_ones_are_not(self):
        proj = make_project()
        flow(proj, "plan-approve")
        flow(proj, "status")
        flow(proj, "lint")
        text = journal(proj)
        self.assertIn("| CMD\nflow plan-approve -> exit 0", text)
        self.assertNotIn("flow status", text)
        self.assertNotIn("flow lint", text)

    def test_summary_path_and_export(self):
        proj = make_project()
        (proj / "tmp" / "flow" / "flow-issues.md").unlink()  # make_project approved the plan: that command is already journaled
        self.assertIn("none yet", flow(proj, "issues").stdout)
        flow(proj, "issue", "one")
        flow(proj, "issue", "two", "--kind", "INIT")
        out = flow(proj, "issues").stdout
        self.assertIn("NOTE=1", out)
        self.assertIn("INIT=1", out)
        self.assertTrue(flow(proj, "issues", "--path").stdout.strip().endswith("flow-issues.md"))
        target = proj / "copy.md"
        self.assertEqual(0, flow(proj, "issues", "--export", str(target)).returncode)
        self.assertEqual(journal(proj), target.read_text(encoding="utf-8"))

    def test_attempts_stops_and_the_brief_land_in_the_journal(self):
        proj = multi_project(3, breakers={"min_steps": 2, "avg_attempts": 1.5, "advisory": []}, autopilot={})
        r = flow(proj, "autopilot", env={"FAKE_FAIL_FIRST": "1"})
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        text = journal(proj)
        self.assertIn("| ATTEMPT | S01 | attempt 1", text)
        self.assertIn("| PASS | S01", text)
        self.assertIn("| STOP |", text)
        self.assertIn("circuit breaker", text)
        self.assertIn("flow autopilot", text)

    def test_the_journal_never_dirties_the_tree(self):
        proj = make_project()
        flow(proj, "issue", "note")
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip())
        self.assertIn("flow-issues.md", (proj / ".gitignore").read_text(encoding="utf-8"))


class AdvisoryBreakers(Breakers):
    def test_same_fingerprint_and_slow_step_only_write_a_note_by_default(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {})
            for s in ("S01", "S02", "S03"):
                self._record(cfg, s, 1, "worker", "FAIL", fp="abc")
            self.assertIsNone(breakers.evaluate(cfg))
            self.assertIsNone(breakers.evaluate(cfg))
            self.assertEqual(1, journal(proj).count("same_fp_steps (advisory"), "one note per distinct reason, not one per evaluation")
            for s, sec in (("S10", 20), ("S11", 25), ("S12", 22), ("S13", 400)):
                self._record(cfg, s, 1, "worker", "PASS", sec=sec)
            self.assertIsNone(breakers.evaluate(cfg))
            self.assertIn("time_factor (advisory", journal(proj))

    def test_escalation_streak_still_stops(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"min_steps": 2})
            for s in ("S01", "S02"):
                self._record(cfg, s, 1, "worker", "FAIL")
                self._record(cfg, s, 2, "escalation", "PASS")
            self.assertIn("escalation model", breakers.evaluate(cfg))

    def test_an_empty_advisory_list_restores_the_stop(self):
        proj = make_project()
        with FlowlibIn(proj):
            from flowlib import breakers
            cfg = self._cfg(proj, {"advisory": []})
            for s in ("S01", "S02", "S03"):
                self._record(cfg, s, 1, "worker", "FAIL", fp="abc")
            self.assertIn("same error fingerprint", breakers.evaluate(cfg))


class SpecTestGate(unittest.TestCase):
    TWO = ("import unittest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(len('ab'), 2)\n"
           "    def test_b(self):\n        self.assertEqual(len('abc'), 3)\n")

    def _check(self, text, **gates):
        proj = make_project()
        (proj / "AGENT" / "spec-tests" / "S01" / "tests").mkdir(parents=True)
        (proj / "AGENT" / "spec-tests" / "S01" / "tests" / "test_x.py").write_text(text, encoding="utf-8")
        with FlowlibIn(proj):
            from flowlib import specs
            from flowlib.config import Cfg
            from flowlib.lint import is_test_path
            cfg = Cfg(proj)
            cfg.data.setdefault("gates", {}).update(gates)
            return specs._gate_errors(cfg, SimpleNamespace(id="S01"), "tests/test_x.py", is_test_path)

    def test_one_assertion_per_test_is_a_plan_error_under_the_default_rule(self):
        errs = self._check(self.TWO)
        self.assertEqual(1, len(errs), errs)
        self.assertIn("2 assertions for 2 tests", errs[0])
        self.assertIn("needs >= 2 per test", errs[0])

    def test_two_assertions_per_test_pass_and_the_configured_minimum_is_honoured(self):
        ok = self.TWO.replace("self.assertEqual(len('ab'), 2)", "self.assertEqual(len('ab'), 2)\n        self.assertTrue('a' in 'ab')")
        ok = ok.replace("self.assertEqual(len('abc'), 3)", "self.assertEqual(len('abc'), 3)\n        self.assertIn('b', 'abc')")
        self.assertEqual([], self._check(ok))
        self.assertEqual([], self._check(self.TWO, min_asserts_per_test=1))

    def test_a_skipped_test_is_refused(self):
        errs = self._check(self.TWO.replace("    def test_a", "    @unittest.skip('x')\n    def test_a"), min_asserts_per_test=1)
        self.assertTrue(any("skipped" in e for e in errs), errs)


def publish_project(**release):
    rel = {"name": "Demo", "publish_cmd": [sys.executable, "-c",
           "import os,sys;os.makedirs(sys.argv[1],exist_ok=True);open(os.path.join(sys.argv[1],'app.exe'),'w').write('x')", "{out}"]}
    rel.update(release)
    proj = make_project(flow_cfg={"release": rel})
    (proj / "VERSION").write_text("1.101\n", encoding="utf-8")
    sh(["git", "add", "-A"], proj)
    sh(["git", "commit", "-q", "-m", "version"], proj)
    return proj


class Publish(unittest.TestCase):
    def test_binaries_go_to_release_name_version(self):
        proj = publish_project()
        r = flow(proj, "publish")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("PUBLISH: OK dir=RELEASE/Demo-1.101 version=1.101 files=1", r.stdout)
        self.assertTrue((proj / "RELEASE" / "Demo-1.101" / "app.exe").is_file())
        self.assertNotIn("PUBLISH: WARN", r.stdout)
        self.assertEqual("", sh(["git", "status", "--porcelain"], proj).stdout.strip(), "RELEASE/ must not dirty the tree")

    def test_the_same_version_replaces_the_folder_and_a_new_version_gets_its_own(self):
        proj = publish_project()
        flow(proj, "publish")
        (proj / "RELEASE" / "Demo-1.101" / "stale.txt").write_text("old", encoding="utf-8")
        flow(proj, "publish")
        self.assertFalse((proj / "RELEASE" / "Demo-1.101" / "stale.txt").exists())
        (proj / "VERSION").write_text("1.102\n", encoding="utf-8")
        flow(proj, "publish")
        self.assertTrue((proj / "RELEASE" / "Demo-1.101" / "app.exe").is_file())
        self.assertTrue((proj / "RELEASE" / "Demo-1.102" / "app.exe").is_file())

    def test_no_publish_command_is_a_skip_not_an_error(self):
        proj = make_project()
        r = flow(proj, "publish")
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertIn("PUBLISH: SKIP stack 'python-unittest' has no publish command", r.stdout)
        self.assertFalse((proj / "RELEASE").exists())

    def test_only_release_is_allowed_as_the_root_folder(self):
        for bad in ("dist/{name}-{version}", "RELEASE", "RELEASE/../x", "/abs/{version}"):
            proj = publish_project(publish_dir=bad)
            r = flow(proj, "publish")
            self.assertEqual(1, r.returncode, (bad, r.stdout))
            self.assertIn("release.publish_dir must be RELEASE/", r.stdout)

    def test_failing_or_empty_output_is_a_failure(self):
        proj = publish_project(publish_cmd=[sys.executable, "-c", "import sys; sys.exit(3)"])
        r = flow(proj, "publish")
        self.assertEqual(1, r.returncode)
        self.assertIn("PUBLISH: FAIL exit=3 files=0", r.stdout)
        proj = publish_project(publish_cmd=[sys.executable, "-c", "pass"])
        r = flow(proj, "publish")
        self.assertEqual(1, r.returncode)
        self.assertIn("files=0", r.stdout)

    def test_dry_run_runs_nothing(self):
        proj = publish_project()
        r = flow(proj, "publish", "--dry-run")
        self.assertIn("PUBLISH: DRY-RUN", r.stdout)
        self.assertIn("RELEASE", r.stdout)
        self.assertFalse((proj / "RELEASE").exists())

    def test_dotnet_publishes_the_single_executable_project(self):
        proj = make_project(stack="dotnet")
        for rel, out in (("src/App/App.csproj", "WinExe"), ("src/Core/Core.csproj", "Library"), ("tests/T/T.csproj", "Exe")):
            (proj / rel).parent.mkdir(parents=True, exist_ok=True)
            (proj / rel).write_text(f"<Project><PropertyGroup><OutputType>{out}</OutputType></PropertyGroup></Project>", encoding="utf-8")
        (proj / "VERSION").write_text("1.101\n", encoding="utf-8")
        r = flow(proj, "publish", "--dry-run")
        self.assertIn("dotnet publish src/App/App.csproj -c Release -o", r.stdout, r.stdout + r.stderr)
        self.assertIn("RELEASE", r.stdout)

    def test_a_bad_placeholder_or_a_string_command_is_a_verdict_not_a_traceback(self):
        for kw, text in ((dict(publish_dir="RELEASE/{name}-{ver}"), "not valid"),
                         (dict(publish_cmd=[sys.executable, "-c", "pass", "{nope}"]), "unknown placeholder"),
                         (dict(publish_cmd="dotnet publish"), "must be a list")):
            proj = publish_project(**kw)
            r = flow(proj, "publish")
            self.assertEqual(1, r.returncode, (kw, r.stdout))
            self.assertIn("PUBLISH: FAIL", r.stdout)
            self.assertIn(text, r.stdout)
            self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_a_drive_letter_inside_the_pattern_is_refused(self):
        proj = publish_project(publish_dir="RELEASE/C:/{name}-{version}")
        r = flow(proj, "publish")
        self.assertEqual(1, r.returncode)
        self.assertIn("release.publish_dir must be RELEASE/", r.stdout)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_release_folder_that_is_a_link_is_refused_and_nothing_outside_is_touched(self):
        proj = publish_project()
        outside = proj.parent / (proj.name + "_elsewhere")
        (outside / "Demo-1.101").mkdir(parents=True)
        (outside / "Demo-1.101" / "keep.txt").write_text("precious", encoding="utf-8")
        os.symlink(outside, proj / "RELEASE")
        r = flow(proj, "publish")
        self.assertEqual(1, r.returncode, r.stdout)
        self.assertIn("is a link that leaves the project", r.stdout)
        self.assertEqual("precious", (outside / "Demo-1.101" / "keep.txt").read_text(encoding="utf-8"))

    def test_a_failed_publish_keeps_the_previous_release_of_that_version(self):
        proj = publish_project()
        self.assertEqual(0, flow(proj, "publish").returncode)
        cfgp = proj / "AGENT" / "flow.json"
        import json
        cfg = json.loads(cfgp.read_text(encoding="utf-8"))
        cfg["release"]["publish_cmd"] = [sys.executable, "-c", "import os,sys;os.makedirs(sys.argv[1]);open(os.path.join(sys.argv[1],'half.bin'),'w').write('x');sys.exit(5)", "{out}"]
        cfgp.write_text(json.dumps(cfg), encoding="utf-8")
        r = flow(proj, "publish")
        self.assertEqual(1, r.returncode)
        self.assertIn("previous release of this version, if any, is untouched", r.stdout)
        self.assertTrue((proj / "RELEASE" / "Demo-1.101" / "app.exe").is_file())
        self.assertFalse((proj / "RELEASE" / "Demo-1.101" / "half.bin").exists())
        self.assertEqual(["Demo-1.101"], sorted(p.name for p in (proj / "RELEASE").iterdir()), "no stage folder is left behind")

    def test_a_failed_final_does_not_publish(self):
        proj = publish_project()
        r = flow(proj, "final")
        self.assertNotEqual(0, r.returncode)
        self.assertNotIn("PUBLISH", r.stdout)
        self.assertFalse((proj / "RELEASE").exists())


if __name__ == "__main__":
    unittest.main()


class ArchitectGuide(unittest.TestCase):
    def test_the_guide_is_installed_into_every_project_and_the_manuals_point_to_it(self):
        proj = make_project()
        guide = (proj / "AGENT" / "ARCHITECT_GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("32 768 tokens", guide)
        self.assertIn("REQUIREMENTS_TEMPLATE.md", guide)
        self.assertIn("ARCHITECT_GUIDE.md", (proj / "AGENT" / "SUPERVISOR.md").read_text(encoding="utf-8"))
        self.assertIn("ARCHITECT_GUIDE.md", (proj / "AGENT" / "PLANNER.md").read_text(encoding="utf-8"))
        self.assertTrue((TEMPLATE / "REQUIREMENTS_TEMPLATE.md").is_file())

    def test_lint_warns_when_a_step_reads_too_many_tokens(self):
        proj = make_project()
        big = "x = 1  # " + "padding " * 8 + "\n"
        (proj / "src" / "big_a.py").write_text(big * 700, encoding="utf-8")  # ~ 35K chars: ~11K tokens at chars/3
        plan = (proj / "AGENT" / "STEPS.md").read_text(encoding="utf-8").replace("Files: `src/tok.py` (new), `tests/test_tok.py` (new)",
                                                                                 "Files: `src/tok.py` (new), `src/big_a.py`, `tests/test_tok.py` (new)")
        (proj / "AGENT" / "STEPS.md").write_text(plan, encoding="utf-8")
        out = flow(proj, "lint").stdout
        self.assertIn("LINT: WARN S01: the existing files it edits/reads are ~", out)
        self.assertIn("(> 9000)", out)
        small = plan.replace("`src/big_a.py`, ", "")
        (proj / "AGENT" / "STEPS.md").write_text(small, encoding="utf-8")
        self.assertNotIn("edits/reads are", flow(proj, "lint").stdout)
