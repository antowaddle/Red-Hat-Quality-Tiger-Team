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

    def test_trace_falls_back_to_jira_component(self):
        result = trace_repo.trace(self.bugs[1], self.profiles)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["signal"], "jira_component")

    def test_trace_leaves_untraceable_bug_unknown(self):
        result = trace_repo.trace(self.bugs[2], self.profiles)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["repo"])

    def test_census_mode_resolves_by_fix_pr_without_profiles(self):
        result = trace_repo.trace(self.bugs[0], [])
        self.assertEqual(result["status"], "resolved_unprofiled")
        self.assertEqual(result["repo"], "opendatahub-io/odh-model-controller")
        self.assertIsNone(result["team"])

    def test_census_mode_cannot_resolve_bugs_without_a_pr(self):
        result = trace_repo.trace(self.bugs[1], [])
        self.assertEqual(result["status"], "component_only")
        self.assertEqual(result["component"], "Model Serving")

    def test_component_only_without_any_component_is_unknown(self):
        result = trace_repo.trace(self.bugs[2], [])
        self.assertEqual(result["status"], "unknown")

    def test_ambiguous_keywords_do_not_resolve(self):
        second = dict(self.profiles[0])
        second["team"] = "rival"
        second["jira_components"] = []
        second["area_labels"] = []
        second["repos"] = [{"name": "opendatahub-io/kserve", "role": "fix", "guest_tests": []}]
        result = trace_repo.trace(self.bugs[1], [self.profiles[0], second])
        # components match only the first profile, so this still resolves deterministically
        self.assertEqual(result["signal"], "jira_component")

        bug = dict(self.bugs[2])
        bug["summary"] = "model serving model controller isvc regression"
        result = trace_repo.trace(bug, [self.profiles[0], second])
        self.assertEqual(result["status"], "ambiguous")

    # --- Source block ----------------------------------------------------

    def test_source_block_names_the_repo_and_the_guest_test_repo(self):
        result = trace_repo.trace(self.bugs[3], [])
        self.assertEqual(result["status"], "resolved_unprofiled")
        self.assertEqual(result["signal"], "source_block")
        self.assertEqual(result["repo"], "opendatahub-io/opendatahub-operator")
        self.assertEqual(result["guest_repos"], ["opendatahub-io/opendatahub-tests"])
        self.assertEqual(result["component"], "AI Core Platform")

    def test_source_block_beats_a_fix_pr(self):
        bug = dict(self.bugs[3])
        bug["comments"] = ["fixed in https://github.com/other-org/other-repo/pull/4"]
        result = trace_repo.trace(bug, [])
        self.assertEqual(result["signal"], "source_block")
        self.assertEqual(result["repo"], "opendatahub-io/opendatahub-operator")

    # --- classification --------------------------------------------------

    def test_classifies_auto_filed_test_failure(self):
        result = trace_repo.trace(self.bugs[4], [])
        self.assertEqual(result["kind"], "test_failure")
        self.assertEqual(result["tfa"]["test"], "test_maas_inference_with_new_api_key_post_upgrade")
        self.assertEqual(result["component"], "Model as a Service")

    def test_test_only_ticket_is_still_analysed(self):
        # Only CVEs are excluded. A [TEST ONLY] ticket is analysed and judged like any other.
        result = trace_repo.trace(self.bugs[5], [])
        self.assertEqual(result["kind"], "product")

    def test_cve_ticket_is_excluded(self):
        bug = dict(self.bugs[0])
        bug["summary"] = "CVE-2026-114406 rhoai/odh-dashboard-rhel9: Distrust eMudhra intermediate CA certificates [rhoai-3.5]"
        bug["labels"] = ["SecurityTracking"]
        self.assertEqual(trace_repo.classify(bug)["kind"], "noise")

    def test_housekeeping_tickets_are_analysed_not_excluded(self):
        for summary in (
            "Investigate and remediate CHI grade for image odh-dashboard-rhel9 [v3.5]",
            "[Build Failure] odh-dashboard - RHOAI 3.4 (3.4.5)",
            "Stale odh-dashboard-operator-rhel9 image in quay.io",
            "Sync latest Dashboard 3.6 Code downstream",
            "Conforma violation: test.no_failed_tests (validate-fbc)",
        ):
            bug = dict(self.bugs[0])
            bug["summary"] = summary
            self.assertEqual(
                trace_repo.classify(bug)["kind"], "product", f"{summary!r} must not be excluded"
            )

    def test_classifies_plain_defect_as_product(self):
        result = trace_repo.trace(self.bugs[0], [])
        self.assertEqual(result["kind"], "product")

    def test_task_ticket_is_not_analysed(self):
        # RHAI-1003 is a Task: no failure mode, excluded from analysis.
        result = trace_repo.trace(self.bugs[2], [])
        self.assertEqual(result["kind"], "not_a_bug")
        self.assertIn("Task", result["kind_reason"])

    def test_open_bug_is_excluded_because_it_was_never_fixed(self):
        bug = dict(self.bugs[0])
        bug["status"] = "In Progress"
        result = trace_repo.trace(bug, [])
        self.assertEqual(result["kind"], "open")
        self.assertIn("not yet fixed", result["kind_reason"])

    def test_closed_and_release_pending_are_analysed(self):
        for status in ("Closed", "Done", "Release Pending"):
            bug = dict(self.bugs[0])
            bug["status"] = status
            self.assertEqual(trace_repo.classify(bug)["kind"], "product", status)

    def test_missing_issuetype_is_still_analysed(self):
        # Absent data is not proof it is not a Bug; do not silently drop the ticket.
        bug = dict(self.bugs[0])
        bug.pop("issuetype", None)
        self.assertEqual(trace_repo.classify(bug)["kind"], "product")

    # --- who filed it ----------------------------------------------------

    def test_filed_by_lifts_the_bot_and_its_workflow(self):
        bug = {"reporter": "devtestops jira bot",
               "description": "**Created by TFA Sign-Off workflow**\n\nComponent: feature-store"}
        self.assertEqual(trace_repo.filed_by(bug),
                         {"reporter": "devtestops jira bot", "origin": "TFA Sign-Off workflow"})

        bug = {"reporter": "rhoaieng automationbot",
               "description": "**Automated E2E blocker bug filed by the e2e-failure-triage automation.**"}
        self.assertEqual(trace_repo.filed_by(bug)["origin"], "e2e-failure-triage automation")

    def test_filed_by_is_none_for_a_hand_written_ticket(self):
        self.assertIsNone(trace_repo.filed_by({"description": "steps to reproduce ..."}))

    def test_report_puts_the_filer_in_the_evidence_column(self):
        data = self._records()
        data["bugs"][1]["filed_by"] = {"reporter": "devtestops jira bot",
                                       "origin": "TFA Sign-Off workflow"}
        md = report_mod.render_markdown(data)
        self.assertIn("filed by devtestops jira bot via TFA Sign-Off workflow", md)
        html = report_mod.render_html(data)
        self.assertIn("filed by devtestops jira bot", html)

    # --- inventory -------------------------------------------------------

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

    def test_inventory_cache_is_revision_keyed(self):
        cache = self.tmp / "cache"
        first = inventory_mod.inventory_cached(self.repo, "x/y", cache)
        second = inventory_mod.inventory_cached(self.repo, "x/y", cache)
        self.assertFalse(first["from_cache"])
        self.assertTrue(second["from_cache"])

    # --- prefilter -------------------------------------------------------

    def test_prefilter_ranks_the_rbac_test_first(self):
        traced = trace_repo.trace_all(self.bugs[:1], self.profiles)
        inv = inventory_mod.inventory(self.repo, "opendatahub-io/odh-model-controller")
        out = prefilter_mod.prefilter_all(traced, [inv], top=5)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["candidates"], "expected at least one candidate")
        self.assertEqual(out[0]["candidates"][0]["name"], "TestIsvcRBACForbidden")

    def test_prefilter_skips_unresolved_bugs(self):
        traced = trace_repo.trace_all(self.bugs[2:], self.profiles)
        inv = inventory_mod.inventory(self.repo, "opendatahub-io/odh-model-controller")
        out = prefilter_mod.prefilter_all(traced, [inv], top=5)
        self.assertEqual(out[0]["candidates"], [])
        self.assertIn("skipped", out[0])

    def test_prefilter_needs_evidence_not_just_assertions(self):
        # Regression: a bug with no entities and no source paths used to shortlist every test
        # that had assertions, which flooded the judge with unrelated files.
        bug = dict(self.bugs[0])
        bug["summary"] = "Perform final validation of all UI changes"
        bug["description"] = ""
        inv = inventory_mod.inventory(self.repo, "x/y")
        out = prefilter_mod.candidates_for(bug, inv, top=5)
        self.assertEqual(out["candidates"], [])

    # --- sibling-test discovery -----------------------------------------

    def test_source_path_is_extracted_from_description(self):
        paths = prefilter_mod.source_paths({
            "summary": "",
            "description": "backend/src/utils/proxy.ts:86 and :236 register proxies",
        })
        self.assertEqual(paths, ["backend/src/utils/proxy.ts"])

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

    def test_sibling_match_beats_keyword_score(self):
        bug = dict(self.bugs[0])
        bug["description"] = "Broken in pkg/inferenceservice.go."
        inv = inventory_mod.inventory(self.repo, "x/y")
        out = prefilter_mod.candidates_for(bug, inv, top=10)
        sibling = [c for c in out["candidates"] if c["via"] == "sibling_test"]
        keyword = [c for c in out["candidates"] if c["via"] == "keyword"]
        self.assertTrue(sibling)
        if keyword:
            self.assertGreater(sibling[0]["score"], keyword[0]["score"])

    # --- fix PR files ----------------------------------------------------

    def test_host_repo_mappings_are_read_as_a_registry(self):
        # quality-repo-analysis already maps Jira components to repos. Read it directly
        # instead of asking anyone to maintain a second registry.
        path = self.tmp / "repo_mappings.json"
        path.write_text(json.dumps({"mappings": [
            {"repo": "opendatahub-io/odh-dashboard", "jira_component": "AI Core Dashboard",
             "jira_project": "RHOAIENG", "tier": "downstream"},
            {"repo": "opendatahub-io/mod-arch-library", "jira_component": "AI Core Dashboard",
             "jira_project": "RHOAIENG", "tier": "downstream"},
            {"repo": "kserve/kserve", "jira_component": "Model Serving"},
            {"repo": "no-component/repo"},
        ]}), encoding="utf-8")
        entries = profiles_mod.load_profiles(path)
        dashboard = next(e for e in entries if e["jira_components"] == ["AI Core Dashboard"])
        self.assertEqual([r["name"] for r in dashboard["repos"]],
                         ["opendatahub-io/odh-dashboard", "opendatahub-io/mod-arch-library"])
        self.assertEqual([r["role"] for r in dashboard["repos"]], ["downstream", "downstream"])
        self.assertNotIn("Model Serving", [e["team"] for e in entries])
        self.assertEqual(len(entries), 2)

    def test_pr_urls_are_found_across_the_ticket(self):
        bug = {
            "description": "Broken, see https://github.com/o/r/pull/12.",
            "comments": ["Fixed by https://github.com/o/r/pull/13 and https://github.com/o/r/pull/12"],
            "links": ["https://github.com/o/r/pull/14"],
        }
        self.assertEqual(pr_files_mod.pr_urls(bug), [
            "https://github.com/o/r/pull/12",
            "https://github.com/o/r/pull/13",
            "https://github.com/o/r/pull/14",
        ])

    def test_pr_files_drop_bookkeeping_paths(self):
        self.assertTrue(pr_files_mod.is_source("pkg/inferenceservice.go"))
        self.assertFalse(pr_files_mod.is_source("CHANGELOG.md"))
        self.assertFalse(pr_files_mod.is_source("package-lock.json"))
        self.assertFalse(pr_files_mod.is_source(".github/workflows/ci.yaml"))
        self.assertFalse(pr_files_mod.is_source("vendor/github.com/x/y.go"))

    def test_enrich_reads_the_fix_pr_and_keeps_source_paths(self):
        seen = []

        def runner(url):
            seen.append(url)
            return {"state": "MERGED", "merged_at": "2026-01-01T00:00:00Z",
                    "files": ["pkg/inferenceservice.go", "CHANGELOG.md", "go.sum"]}

        bugs = [{"key": "RHAI-1", "comments": ["https://github.com/o/r/pull/12"]}]
        out, summary = pr_files_mod.enrich(bugs, runner=runner)
        self.assertEqual(seen, ["https://github.com/o/r/pull/12"])
        self.assertEqual(out[0]["fix_files"], ["pkg/inferenceservice.go"])
        self.assertEqual(out[0]["fix_prs"][0]["state"], "MERGED")
        self.assertEqual(summary["bugs_with_files"], 1)

    def test_enrich_survives_a_failing_gh_and_says_so(self):
        def runner(url):
            raise RuntimeError("gh: not authenticated")

        bugs = [{"key": "RHAI-1", "comments": ["https://github.com/o/r/pull/12"]}]
        out, summary = pr_files_mod.enrich(bugs, runner=runner)
        self.assertNotIn("fix_files", out[0])
        self.assertEqual(summary["prs_failed"], 1)
        self.assertEqual(out[0]["fix_pr_errors"][0]["url"],
                         "https://github.com/o/r/pull/12")

    def test_enrich_caches_pr_results(self):
        calls = []

        def runner(url):
            calls.append(url)
            return {"state": "MERGED", "merged_at": None, "files": ["a/b.go"]}

        cache = self.tmp / "pr-files.json"
        bugs = [{"key": "RHAI-1", "links": ["https://github.com/o/r/pull/12"]}]
        pr_files_mod.enrich(bugs, cache_path=cache, runner=runner)
        _, summary = pr_files_mod.enrich(
            [{"key": "RHAI-1", "links": ["https://github.com/o/r/pull/12"]}],
            cache_path=cache, runner=runner,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(summary["cached"], 1)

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

    def test_trace_warns_when_collection_dropped_the_text(self):
        bugs = self.tmp / "thin.json"
        bugs.write_text(json.dumps({"bugs": [
            {"key": "RHAI-1", "summary": "a", "issuetype": "Bug", "status": "Closed",
             "components": ["AI Core Dashboard"]},
        ]}), encoding="utf-8")
        step = subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), "trace",
             "--bugs", str(bugs),
             "--profiles", str(SCRIPTS / "components.json"),
             "--out", str(self.tmp / "traced.json")],
            capture_output=True, text=True,
        )
        self.assertIn("WARNING", step.stdout)
        self.assertIn("re-collect", step.stdout)

    def test_pr_files_cli_rewrites_traced_json(self):
        traced = self.tmp / "traced.json"
        traced.write_text(json.dumps({"mode": "registry: 1 entries", "bugs": [
            {"key": "RHAI-1", "trace": {"status": "resolved"}, "comments": []}
        ]}), encoding="utf-8")
        step = subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), "pr-files",
             "--bugs", str(traced), "--out", str(traced),
             "--cache", str(self.tmp / "pr-cache.json")],
            capture_output=True, text=True,
        )
        self.assertEqual(step.returncode, 0, step.stderr)
        self.assertIn("0 bugs link a PR", step.stdout)
        self.assertEqual(_load(traced)["mode"], "registry: 1 entries")

    # --- report ----------------------------------------------------------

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

    def test_report_rolls_up_and_escapes(self):
        data = self._records()
        # A GAP's evidence is its rationale, so that is what must be escaped.
        data["bugs"][0]["rationale"] = '<script>alert(1)</script>'
        html = report_mod.render_html(data)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)
        stats = report_mod.rollup(data["bugs"])
        self.assertEqual(stats["counts"]["GAP"], 1)
        self.assertEqual(stats["counts"]["UNKNOWN"], 1)
        self.assertEqual(stats["reviewed"], 0)
        self.assertIn("Draft", html)

    def test_report_markdown_and_jira_link(self):
        md = report_mod.render_markdown(self._records())
        self.assertIn("RHAI-1001", md)
        self.assertIn("GAP", md)
        html = report_mod.render_html(self._records())
        self.assertIn("https://issues.redhat.com/browse/RHAI-1001", html)

    def test_rejected_jira_base_is_ignored(self):
        html = report_mod.render_html(self._records(), jira_base="javascript:alert(1)")
        self.assertNotIn("javascript:alert", html)
        self.assertIn("https://issues.redhat.com/browse/RHAI-1001", html)

    def test_evidence_links_to_the_repo_at_the_revision(self):
        data = self._records()
        data["bugs"][0]["revision"] = "abc123"
        html = report_mod.render_html(data)
        self.assertIn("github.com/opendatahub-io/odh-model-controller/blob/abc123/pkg/inferenceservice_test.go#L14", html)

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

    def test_skipped_bug_rationale_fails_validation(self):
        records = self._complete_records()
        records["bugs"][0]["rationale"] = "Not judged in this run: no description fetched."
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("not assessed" in i for i in issues))

    def test_unknown_without_reason_code_fails(self):
        records = self._complete_records()
        del records["bugs"][1]["reason_code"]
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("reason_code" in i for i in issues))

    def test_covered_without_assertion_fails(self):
        records = self._complete_records()
        records["bugs"][0] = {"key": "RHAI-1001", "verdict": "COVERED",
                              "test_path": "a_test.go", "rationale": "trust me"}
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("no quoted assertion" in i for i in issues))

    def test_excluded_bugs_do_not_need_records(self):
        traced = [{"key": "RHAI-1001", "trace": {"kind": "noise"}},
                  {"key": "RHAI-1002", "trace": {"kind": "not_a_bug"}},
                  {"key": "RHAI-1003", "trace": {"kind": "open"}}]
        self.assertEqual(validate_mod.validate(traced, []), [])

    def test_incomplete_banner_is_rendered(self):
        data = self._records()
        data["incomplete"] = ["RHAI-1003: analysed but has no record at all"]
        self.assertIn("INCOMPLETE", report_mod.render_markdown(data))
        self.assertIn("INCOMPLETE", report_mod.render_html(data))

    def test_obsolete_needs_the_change_that_removed_it(self):
        records = self._complete_records()
        records["bugs"][0] = {"key": "RHAI-1001", "verdict": "OBSOLETE",
                              "rationale": "the module was deleted"}
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertTrue(any("obsoleted_by" in i for i in issues))

        records["bugs"][0]["obsoleted_by"] = "PR #10166 renamed the manifests directory"
        issues = validate_mod.validate(self._traced(), records["bugs"])
        self.assertEqual(issues, [])

    def test_obsolete_renders_as_its_own_bucket(self):
        data = self._records()
        data["bugs"][0] = {"key": "RHAI-1001", "verdict": "OBSOLETE",
                           "obsoleted_by": "PR #10166", "rationale": "path removed",
                           "reviewed_by": None}
        stats = report_mod.rollup(data["bugs"])
        self.assertEqual(stats["counts"]["OBSOLETE"], 1)
        # OBSOLETE is a judgement and stays in the judged table, unlike NOT TESTABLE.
        md = report_mod.render_markdown(data)
        self.assertIn("| RHAI-1001 |", md)
        self.assertIn("OBSOLETE", md)

    def test_outside_profile_count_is_reported(self):
        data = self._records()
        data["bugs"][1]["reason_code"] = "repo_outside_profile"
        stats = report_mod.rollup(data["bugs"])
        self.assertEqual(stats["outside_profile"], 1)
        self.assertIn("another component's repo", report_mod.render_markdown(data))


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


class RegistryTest(unittest.TestCase):
    """One file, many components, each with its own repos."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, entries):
        path = self.tmp / "components.json"
        path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
        return path

    def test_each_entry_carries_its_own_repo(self):
        path = self._write([
            {"component": "AI Core Dashboard", "repos": ["opendatahub-io/odh-dashboard"]},
            {"component": "Notebooks Server", "repos": ["opendatahub-io/odh-workbenches-operator"]},
        ])
        entries = profiles_mod.load_registry(path)
        self.assertEqual(len(entries), 2)
        by_component = {e["jira_components"][0]: e for e in entries}
        self.assertEqual(by_component["AI Core Dashboard"]["repos"][0]["name"],
                         "opendatahub-io/odh-dashboard")
        self.assertEqual(by_component["Notebooks Server"]["repos"][0]["name"],
                         "opendatahub-io/odh-workbenches-operator")

    def test_entry_without_repos_is_skipped_not_guessed(self):
        path = self._write([
            {"component": "AutoML", "repos": []},
            {"component": "AI Hub", "repos": ["opendatahub-io/model-registry-operator"]},
        ])
        entries = profiles_mod.load_registry(path)
        self.assertEqual([e["jira_components"][0] for e in entries], ["AI Hub"])

    def test_all_entries_unmapped_is_an_error(self):
        path = self._write([{"component": "AutoML", "repos": []}])
        with self.assertRaises(profiles_mod.ProfileError):
            profiles_mod.load_registry(path)

    def test_first_component_wins_when_a_ticket_has_several(self):
        # RHAI-19128 carries "AI Core Dashboard" and "AI Core Platform". Jira lists the owning
        # component first, so this must resolve to Dashboard, not come back ambiguous.
        path = self._write([
            {"component": "AI Core Dashboard", "team": "dashboard",
             "repos": ["opendatahub-io/odh-dashboard"]},
            {"component": "AI Core Platform", "team": "platform",
             "repos": ["opendatahub-io/opendatahub-operator"]},
        ])
        entries = profiles_mod.load_registry(path)
        bug = {"key": "RHAI-19128", "summary": "x", "status": "Closed", "issuetype": "Bug",
               "description": "",
               "components": ["AI Core Dashboard", "AI Core Platform"]}
        result = trace_repo.trace(bug, entries)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["repo"], "opendatahub-io/odh-dashboard")

    def test_groups_by_the_component_that_owns_the_repo(self):
        # RHAI-15161 is filed under "DevOps" and "MLflow"; only MLflow has a repo, so it must
        # be reported under MLflow rather than under whichever Jira happened to list first.
        path = self._write([
            {"component": "MLflow", "team": "pipelines",
             "repos": ["opendatahub-io/mlflow-operator"]},
        ])
        entries = profiles_mod.load_registry(path)
        bug = {"key": "RHAI-15161", "summary": "x", "status": "Closed", "issuetype": "Bug",
               "description": "", "components": ["DevOps", "MLflow"]}
        result = trace_repo.trace(bug, entries)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["component"], "MLflow")

    def test_registry_drives_tracing_per_component(self):
        path = self._write([
            {"component": "AI Core Dashboard", "team": "dashboard",
             "repos": ["opendatahub-io/odh-dashboard"]},
            {"component": "Notebooks Server", "team": "notebooks",
             "repos": ["opendatahub-io/odh-workbenches-operator"]},
        ])
        entries = profiles_mod.load_registry(path)
        bug = {"key": "RHAI-1", "summary": "x", "components": ["Notebooks Server"],
               "description": "", "status": "Closed", "issuetype": "Bug"}
        result = trace_repo.trace(bug, entries)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["repo"], "opendatahub-io/odh-workbenches-operator")
        self.assertEqual(result["signal"], "jira_component")

    def test_directory_with_registry_prefers_it(self):
        self._write([{"component": "AI Hub", "repos": ["opendatahub-io/model-registry-operator"]}])
        entries = profiles_mod.load_profiles(self.tmp)
        self.assertEqual(entries[0]["jira_components"], ["AI Hub"])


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

    def test_correct_signs_without_changing_the_verdict(self):
        self._review("--key", "RHAI-2", "--result", "correct", "--by", "conor")
        record = next(r for r in self._load() if r["key"] == "RHAI-2")
        self.assertEqual(record["verdict"], "GAP")
        self.assertEqual(record["reviewed_by"], "conor")
        self.assertIn("reviewed_at", record)

    def test_wrong_replaces_the_verdict_and_keeps_the_original(self):
        self._review("--key", "RHAI-2", "--result", "wrong",
                     "--verdict", "COVERED", "--note", "port test exists", "--by", "conor")
        record = next(r for r in self._load() if r["key"] == "RHAI-2")
        self.assertEqual(record["verdict"], "COVERED")
        self.assertEqual(record["verdict_before"], "GAP")
        self.assertEqual(record["review_note"], "port test exists")

    def test_review_survives_into_a_new_run_and_goes_stale_on_new_revision(self):
        self._review("--key", "RHAI-2", "--result", "correct", "--by", "conor")

        fresh = self.tmp / "fresh.json"
        fresh.write_text(json.dumps({"bugs": [
            {"key": "RHAI-2", "verdict": "GAP", "repo": "o/r", "revision": "aaa"},
            {"key": "RHAI-1", "verdict": "COVERED", "repo": "o/r", "revision": "bbb"},
        ]}), encoding="utf-8")
        step = subprocess.run(
            [sys.executable, str(SCRIPTS / "cli.py"), "review",
             "--records", str(fresh), "--overlay", str(self.overlay), "--apply"],
            capture_output=True, text=True,
        )
        self.assertIn("applied 1", step.stdout)
        records = json.loads(fresh.read_text())["bugs"]
        same = next(r for r in records if r["key"] == "RHAI-2")
        self.assertEqual(same["reviewed_by"], "conor")
        self.assertNotIn("review_stale", same)

    def test_report_counts_only_unstale_checks(self):
        records = [
            {"key": "A", "verdict": "GAP", "reviewed_by": "conor", "rationale": "x"},
            {"key": "B", "verdict": "GAP", "reviewed_by": "conor",
             "review_stale": True, "rationale": "y"},
        ]
        stats = report_mod.rollup(records)
        self.assertEqual(stats["reviewed"], 1)
        self.assertEqual(stats["unchecked_claims"], 1)
        self.assertIn("unchecked", report_mod.render_markdown({"bugs": records}))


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

    def test_summary_without_records_says_not_assessed(self):
        self.assertIn("Not assessed", self._summary({"bugs": []}))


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

    def test_refresh_can_be_disabled(self):
        ok, message = inventory_mod.refresh_repo(Path("/nonexistent"), enabled=False)
        self.assertTrue(ok)
        self.assertEqual(message, "refresh disabled")


if __name__ == "__main__":
    unittest.main()
