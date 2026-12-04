"""End-to-end tests for the deterministic half of historical-bug coverage.

Runs trace -> inventory -> prefilter -> report against fixtures. The judge is the agent's job
and is not tested here; what is tested is that it gets correct, citable candidates and that
the report reflects records faithfully.

    python3 -m unittest discover -s tests/historical_bug_coverage -v
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))

import inventory as inventory_mod  # noqa: E402
import pr_files as pr_files_mod  # noqa: E402
import prefilter as prefilter_mod  # noqa: E402
import profiles as profiles_mod  # noqa: E402
import report as report_mod  # noqa: E402
import trace_repo  # noqa: E402
import validate as validate_mod  # noqa: E402


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        shutil.copytree(HERE / "fixtures" / "repo", self.repo)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t",
             "commit", "-qm", "fixture"],
            cwd=self.repo, check=True,
        )
        self.profiles = profiles_mod.load_profiles(HERE / "fixtures" / "profiles")
        self.bugs = _load(HERE / "fixtures" / "bugs.json")["bugs"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- trace -----------------------------------------------------------

    def test_trace_prefers_fix_pr(self):
        result = trace_repo.trace(self.bugs[0], self.profiles)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["signal"], "fix_pr")
        self.assertEqual(result["team"], "model-serving")

    def test_source_block_beats_a_fix_pr(self):
        bug = dict(self.bugs[3])
        bug["comments"] = ["fixed in https://github.com/other-org/other-repo/pull/4"]
        result = trace_repo.trace(bug, [])
        self.assertEqual(result["signal"], "source_block")
        self.assertEqual(result["repo"], "opendatahub-io/opendatahub-operator")

    # --- classification --------------------------------------------------

    def test_cve_ticket_is_excluded(self):
        bug = dict(self.bugs[0])
        bug["summary"] = "CVE-2026-114406 rhoai/odh-dashboard-rhel9: Distrust eMudhra intermediate CA certificates [rhoai-3.5]"
        bug["labels"] = ["SecurityTracking"]
        self.assertEqual(trace_repo.classify(bug)["kind"], "noise")

    def test_open_bug_is_excluded_because_it_was_never_fixed(self):
        bug = dict(self.bugs[0])
        bug["status"] = "In Progress"
        result = trace_repo.trace(bug, [])
        self.assertEqual(result["kind"], "open")
        self.assertIn("not yet fixed", result["kind_reason"])

    def test_inventory_finds_files_frameworks_and_levels(self):
        data = inventory_mod.inventory(self.repo, "opendatahub-io/odh-model-controller")
        paths = {f["path"]: f for f in data["files"]}
        self.assertIn("pkg/inferenceservice_test.go", paths)
        self.assertIn("cypress/e2e/model.cy.ts", paths)
        self.assertEqual(paths["pkg/inferenceservice_test.go"]["framework"], "go")
        self.assertEqual(paths["cypress/e2e/model.cy.ts"]["framework"], "cypress")
        self.assertEqual(paths["cypress/e2e/model.cy.ts"]["level"], "e2e")
        self.assertNotEqual(data["revision"], "unknown")

    def test_inventory_extracts_named_tests_with_assertions(self):
        data = inventory_mod.inventory(self.repo, "x/y")
        go_file = next(f for f in data["files"] if f["path"].endswith("_test.go"))
        names = [t["name"] for t in go_file["tests"]]
        self.assertIn("TestIsvcRBACForbidden", names)
        rbac = next(t for t in go_file["tests"] if t["name"] == "TestIsvcRBACForbidden")
        self.assertTrue(any("Forbidden" in a for a in rbac["assertions"]))

    def test_prefilter_ranks_the_rbac_test_first(self):
        traced = trace_repo.trace_all(self.bugs[:1], self.profiles)
        inv = inventory_mod.inventory(self.repo, "opendatahub-io/odh-model-controller")
        out = prefilter_mod.prefilter_all(traced, [inv], top=5)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["candidates"], "expected at least one candidate")
        self.assertEqual(out[0]["candidates"][0]["name"], "TestIsvcRBACForbidden")

    def test_named_file_finds_its_sibling_test_first(self):
        bug = dict(self.bugs[0])
        bug["description"] = "Regression introduced in pkg/inferenceservice.go:42."
        inv = inventory_mod.inventory(self.repo, "x/y")
        out = prefilter_mod.candidates_for(bug, inv, top=3)
        self.assertIn("pkg/inferenceservice.go", out["source_paths"])
        top = out["candidates"][0]
        self.assertEqual(top["path"], "pkg/inferenceservice_test.go")
        self.assertEqual(top["via"], "sibling_test")
        self.assertEqual(top["score"], 110.0)

    def test_fix_pr_files_shortlist_the_sibling_test(self):
        # The point of the step: a ticket that names no file at all still gets a real
        # candidate, because the fix PR touched the file the bug lives in.
        bug = {
            "key": "RHAI-1001", "summary": "InferenceService RBAC is rejected",
            "description": "Creating a service fails with Forbidden.",
            "fix_files": ["pkg/inferenceservice.go"],
        }
        bug = dict(bug, trace={"status": "resolved", "kind": "product",
                               "repo": "opendatahub-io/odh-model-controller"})
        inv = inventory_mod.inventory(self.repo, "x/y")
        out = prefilter_mod.candidates_for(bug, inv, top=3)
        top = out["candidates"][0]
        self.assertEqual(top["path"], "pkg/inferenceservice_test.go")
        self.assertEqual(top["via"], "sibling_test")

    def _records(self):
        return {
            "component": "model-serving",
            "jql": "project = RHAI AND priority = Blocker",
            "generated_at": "2026-11-24T10:00:00+00:00",
            "bugs": [
                {
                    "key": "RHAI-1001", "summary": "s", "priority": "Blocker",
                    "team": "model-serving", "repo": "opendatahub-io/odh-model-controller",
                    "verdict": "GAP", "test_path": "pkg/inferenceservice_test.go",
                    "test_line": 14,
                    "assertion": "if !isForbidden(err) {",
                    "rationale": "Asserts Forbidden only for the helper path.",
                    "reviewed_by": None,
                },
                {
                    "key": "RHAI-1003", "summary": "s", "priority": "Blocker",
                    "team": None, "repo": None, "verdict": "UNKNOWN",
                    "test_path": None, "test_line": None, "assertion": None,
                    "rationale": "No fix PR, no matching component, no label, no keyword.",
                    "reviewed_by": None,
                },
            ],
        }

    def test_gap_evidence_leads_with_the_reason(self):
        md = report_mod.render_markdown(self._records())
        gap_line = next(l for l in md.splitlines() if l.startswith("| RHAI-1001"))
        self.assertLess(gap_line.index("Asserts Forbidden"), gap_line.index("code searched"))

    # --- completeness ----------------------------------------------------

    def _traced(self, kinds=("product", "product")):
        return [
            {"key": "RHAI-1001", "trace": {"kind": kinds[0]}},
            {"key": "RHAI-1003", "trace": {"kind": kinds[1] if len(kinds) > 1 else "product"}},
        ]

    def _complete_records(self):
        return {
            "bugs": [
                {"key": "RHAI-1001", "verdict": "GAP", "rationale": "nothing asserts it"},
                {"key": "RHAI-1003", "verdict": "UNKNOWN",
                 "reason_code": "repo_outside_profile", "rationale": "belongs elsewhere"},
            ]
        }

    def test_complete_run_passes_validation(self):
        issues = validate_mod.validate(self._traced(), self._complete_records()["bugs"])
        self.assertEqual(issues, [])

    def test_missing_record_fails_validation(self):
        records = {"bugs": [{"key": "RHAI-1001", "verdict": "GAP", "rationale": "x"}]}
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("no record" in i for i in issues))

    def test_covered_without_assertion_fails(self):
        records = self._complete_records()
        records["bugs"][0] = {"key": "RHAI-1001", "verdict": "COVERED",
                              "test_path": "a_test.go", "rationale": "trust me"}
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("no quoted assertion" in i for i in issues))

class SingleBugModeTest(unittest.TestCase):
    """The batch path is covered elsewhere; single-bug mode must run end to end too."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        shutil.copytree(HERE / "fixtures" / "repo", self.repo)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t",
             "commit", "-qm", "fixture"],
            cwd=self.repo, check=True,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), *args],
            capture_output=True, text=True,
        )

    def test_one_bug_runs_end_to_end_and_renders(self):
        fixture = _load(HERE / "fixtures" / "bugs.json")
        one = [b for b in fixture["bugs"] if b["key"] == "RHAI-1001"]
        bugs = self.tmp / "bugs.json"
        bugs.write_text(json.dumps({"bugs": one}), encoding="utf-8")

        step = self._cli("trace", "--bugs", str(bugs),
                         "--profiles", str(HERE / "fixtures" / "profiles"),
                         "--out", str(self.tmp / "traced.json"))
        self.assertEqual(step.returncode, 0, step.stderr)

        step = self._cli("inventory", "--repo", str(self.repo),
                         "--name", "opendatahub-io/odh-model-controller",
                         "--cache", str(self.tmp / "cache"),
                         "--out", str(self.tmp / "tests.json"))
        self.assertEqual(step.returncode, 0, step.stderr)

        step = self._cli("prefilter", "--bugs", str(self.tmp / "traced.json"),
                         "--tests", str(self.tmp / "tests.json"),
                         "--out", str(self.tmp / "candidates.json"))
        self.assertEqual(step.returncode, 0, step.stderr)

        (self.tmp / "records.json").write_text(json.dumps({"bugs": [{
            "key": "RHAI-1001", "verdict": "GAP",
            "rationale": "nothing asserts the Forbidden path for the shipped Role",
        }]}), encoding="utf-8")

        step = self._cli("report", "--records", str(self.tmp / "records.json"),
                         "--traced", str(self.tmp / "traced.json"),
                         "--out", str(self.tmp / "report.html"),
                         "--md", str(self.tmp / "report.md"))
        self.assertEqual(step.returncode, 0, step.stdout + step.stderr)
        self.assertIn("RHAI-1001", (self.tmp / "report.md").read_text())

    def test_incomplete_single_bug_run_refuses_to_render(self):
        fixture = _load(HERE / "fixtures" / "bugs.json")
        one = [b for b in fixture["bugs"] if b["key"] == "RHAI-1001"]
        bugs = self.tmp / "bugs.json"
        bugs.write_text(json.dumps({"bugs": one}), encoding="utf-8")
        self._cli("trace", "--bugs", str(bugs),
                  "--profiles", str(HERE / "fixtures" / "profiles"),
                  "--out", str(self.tmp / "traced.json"))
        (self.tmp / "records.json").write_text(json.dumps({"bugs": []}), encoding="utf-8")

        step = self._cli("report", "--records", str(self.tmp / "records.json"),
                         "--traced", str(self.tmp / "traced.json"),
                         "--out", str(self.tmp / "report.html"))
        self.assertEqual(step.returncode, 2)
        self.assertFalse((self.tmp / "report.html").exists())


class ReviewTest(unittest.TestCase):
    """Sign-off: gaps only, a person's name, corrections that persist."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.records = self.tmp / "records.json"
        self.overlay = self.tmp / "reviews.json"
        self.records.write_text(json.dumps({"bugs": [
            {"key": "RHAI-1", "verdict": "COVERED", "confidence": "high",
             "repo": "o/r", "revision": "aaa", "rationale": "x",
             "test_path": "a_test.go", "assertion": "assert.X"},
            {"key": "RHAI-2", "verdict": "GAP", "confidence": "high",
             "repo": "o/r", "revision": "aaa", "rationale": "nothing asserts it"},
            {"key": "RHAI-3", "verdict": "COVERED", "confidence": "low",
             "repo": "o/r", "revision": "aaa", "rationale": "y",
             "test_path": "b_test.go", "assertion": "assert.Y"},
        ]}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _review(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), "review",
             "--records", str(self.records), "--overlay", str(self.overlay), *args],
            capture_output=True, text=True,
        )

    def _load(self):
        return json.loads(self.records.read_text(encoding="utf-8"))["bugs"]

    def test_next_is_gap_only(self):
        step = self._review("--next")
        self.assertIn("RHAI-2", step.stdout)          # the GAP
        self._review("--key", "RHAI-2", "--result", "correct")
        step = self._review("--next")
        self.assertIn("nothing left to check", step.stdout)

    def test_wrong_replaces_the_verdict_and_keeps_the_original(self):
        self._review("--key", "RHAI-2", "--result", "wrong",
                     "--verdict", "COVERED", "--note", "port test exists", "--by", "conor")
        record = next(r for r in self._load() if r["key"] == "RHAI-2")
        self.assertEqual(record["verdict"], "COVERED")
        self.assertEqual(record["verdict_before"], "GAP")
        self.assertEqual(record["review_note"], "port test exists")

class SummarySectionTest(unittest.TestCase):
    """The host-report summary names the component and keeps UNKNOWN out of the denominator."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _summary(self, records, *extra):
        path = self.tmp / "records.json"
        path.write_text(json.dumps(records), encoding="utf-8")
        out = self.tmp / "summary.md"
        step = subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), "summary",
             "--records", str(path), "--out", str(out), *extra],
            capture_output=True, text=True,
        )
        self.assertEqual(step.returncode, 0, step.stderr)
        return out.read_text()

    def test_summary_counts_and_denominator(self):
        text = self._summary({"component": "Feature Store", "bugs": [
            {"key": "K-1", "verdict": "COVERED", "summary": "a"},
            {"key": "K-2", "verdict": "PARTIAL", "summary": "b"},
            {"key": "K-3", "verdict": "GAP", "summary": "c"},
            {"key": "K-4", "verdict": "NOT TESTABLE", "summary": "d"},
            {"key": "K-5", "verdict": "UNKNOWN", "reason_code": "needs_triage", "summary": "e"},
        ]}, "--component", "Feature Store",
            "--repos", "opendatahub-io/feast-module-operator")
        self.assertIn("## Historical Bug Coverage — Feature Store", text)
        self.assertIn("1 covered, 1 partial, 1 gap of 3", text)
        self.assertIn("needs_triage", text)
        self.assertIn("opendatahub-io/feast-module-operator", text)

class SuggestionRenderingTest(unittest.TestCase):
    def test_gap_suggestion_appears_in_both_reports(self):
        data = {"bugs": [{"key": "RHAI-1", "verdict": "GAP",
                          "rationale": "nothing asserts it",
                          "suggestion": "Add a Role test."}]}
        md = report_mod.render_markdown(data)
        self.assertIn("Suggested fix", md)
        self.assertIn("Add a Role test.", md)
        html = report_mod.render_html(data)
        self.assertIn("Suggested fix", html)
        self.assertIn("Add a Role test.", html)


class RefreshTest(unittest.TestCase):
    def test_refresh_without_upstream_is_not_fatal(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
        ok, message = inventory_mod.refresh_repo(tmp)
        self.assertTrue(ok)
        self.assertIn("no upstream", message)

if __name__ == "__main__":
    unittest.main()
