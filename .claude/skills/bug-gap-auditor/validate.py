"""Completeness check for a run.

A report may only be produced when every analysed bug carries a real verdict. Three things
are treated as failures rather than warnings:

  - an analysed bug with no record at all
  - a record whose rationale says the bug was not looked at ("not judged", "no description
    fetched") — that is a stopped run wearing an UNKNOWN label
  - an UNKNOWN without one of the reason codes below

The reason codes exist so that "could not determine" means something specific. If none of
them fits, the bug was not actually assessed.
"""

import re

VERDICTS = {"COVERED", "PARTIAL", "GAP", "NOT TESTABLE", "OBSOLETE", "UNKNOWN"}

REASON_CODES = {
    "repo_outside_profile": "the ticket belongs to a repo this profile does not cover",
    "needs_triage": "a test-failure ticket that must be triaged before coverage can be judged",
    "unresolved_repo": "no repo could be resolved for this bug",
    "clone_failure": "the repo could not be cloned or refreshed",
    "unreadable_test": "the relevant test file could not be read",
    "missing_evidence": "the ticket has no observable failure mode to judge",
}

_EXCLUDED_KINDS = ("noise", "not_a_bug", "open")

# Phrases that mean the run skipped the bug. They must never reach a report.
_SKIPPED = [
    re.compile(r"not judged", re.I),
    re.compile(r"no description fetched", re.I),
    re.compile(r"beyond the .{0,20}cap", re.I),
]


def validate(traced_bugs, records):
    """Return a list of human-readable problems. Empty means the run is complete."""
    issues = []
    by_key = {r.get("key"): r for r in records}

    for bug in traced_bugs:
        trace = bug.get("trace") or {}
        if trace.get("kind") in _EXCLUDED_KINDS:
            continue
        if bug.get("key") not in by_key:
            issues.append(f"{bug.get('key')}: analysed but has no record at all")

    for record in records:
        key = record.get("key")
        verdict = (record.get("verdict") or "").upper()
        rationale = record.get("rationale") or ""

        if verdict not in VERDICTS:
            issues.append(f"{key}: verdict {verdict or '(empty)'} is not in the ladder")
            continue

        if not rationale.strip():
            issues.append(f"{key}: no rationale")

        for pattern in _SKIPPED:
            if pattern.search(rationale):
                issues.append(f"{key}: rationale admits the bug was not assessed")
                break

        if verdict == "UNKNOWN":
            if record.get("reason_code") not in REASON_CODES:
                issues.append(
                    f"{key}: UNKNOWN needs a reason_code from {sorted(REASON_CODES)}"
                )
        elif verdict == "OBSOLETE":
            # A judgement about the architecture, not about tests: no assertion to cite, but
            # it must say which change made the failure impossible.
            if not record.get("obsoleted_by"):
                issues.append(
                    f"{key}: OBSOLETE needs obsoleted_by (the change that made it impossible)"
                )
        elif verdict in ("COVERED", "PARTIAL"):
            if not record.get("assertion"):
                issues.append(f"{key}: {verdict} with no quoted assertion")
            if not record.get("test_path"):
                issues.append(f"{key}: {verdict} with no test path")

    return issues
