"""Resolve a bug to a repo, a component, and a team.

RHAI tickets carry two signals that beat anything a profile can hold:

  - a `### Source` block in the description naming the repo(s) the run tested
  - a `components` field keyed to the project's fixed roster

So the order is:

  1. explicit --repo override
  2. repo URLs in the description's Source block
  3. fix-PR URL in comments or links
  4. the ticket's own components, in the order Jira lists them, against the registry

Component is recorded even when the repo cannot be resolved: it is the grouping key the report
uses, and it is the vocabulary the org already speaks.

Tickets are also classified, because most RHAI blockers are auto-generated test failures,
housekeeping, or still open, and treating them as product defects corrupts the gap count.
"""

import re

_PR_URL = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")
_REPO_URL = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)")
_PR_SHORT = re.compile(r"\b([\w.-]+)/([\w.-]+)#(\d+)\b")
_SOURCE_HEAD = re.compile(r"^[#*]*\s*Source\b[:\s]*$", re.I | re.M)

# Path segments that mean the URL is not a repo root.
_NON_REPO_SEGMENTS = {"issues", "pull", "tree", "blob", "releases", "actions", "wiki"}

# A bug can only recur if it was fixed. Statuses in this set mean "fixed and closed out";
# anything else is still open, and the recurrence question does not apply yet.
RESOLVED_STATUSES = {"closed", "done", "resolved", "release pending", "verified"}

# Only CVE/GHSA image and dependency updates are excluded automatically: the fix is a version
# bump and the registry is the oracle, so there is no behaviour to assert.
#
# Everything else is analysed, including tickets that look like housekeeping. A CHI grade, a
# build failure or a "[TEST ONLY]" ticket may still name a real behaviour that nothing covers,
# and silently dropping them is how a gap report flatters itself. If such a ticket has no
# observable failure mode, the verdict says NOT TESTABLE or UNKNOWN — visibly, per bug.
NOISE_PATTERNS = [
    ("cve", re.compile(
        r"\bCVE-\d{4}-\d+|\bGHSA-[\w-]+|\bfix cves?\b|prerelease-cve-remediation", re.I)),
]

TEST_FAILURE = re.compile(r"^\[[^\]]+\]\s*Failed tests?\b", re.I)

# Who filed the ticket matters: a bot-filed ticket records what failed, not why. The workflow
# name is only in the description, so lift it out here and carry it into the report.
_ORIGIN_PATTERNS = [
    re.compile(r"created by (?:the )?([\w \-]{3,40}?workflow)", re.I),
    re.compile(r"filed by (?:the )?([\w \-]{3,40}?automation)", re.I),
]


def filed_by(bug):
    """Who opened the ticket, and which workflow it came from."""
    reporter = (bug.get("reporter") or "").strip() or None
    description = bug.get("description") or ""
    origin = None
    for pattern in _ORIGIN_PATTERNS:
        match = pattern.search(description)
        if match:
            origin = match.group(1).strip()
            break
    if not reporter and not origin:
        return None
    return {"reporter": reporter, "origin": origin}

TFA_FIELDS = re.compile(r"^\s*\*{0,2}(Component|Test|Class)\*{0,2}\s*:\s*(.+)$", re.I | re.M)


def bug_text(bug):
    parts = [bug.get("summary") or "", bug.get("description") or ""]
    parts.extend(bug.get("comments") or [])
    return "\n".join(parts)


def _dedupe(names):
    seen, out = set(), []
    for name in names:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            out.append(name)
    return out


def repos_in(text):
    """Every org/repo referenced by a GitHub URL in the text, in first-seen order."""
    names = []
    for match in _REPO_URL.finditer(text):
        org, repo = match.group(1), match.group(2)
        if repo.lower() in _NON_REPO_SEGMENTS:
            continue
        names.append(f"{org}/{repo}")
    return _dedupe(names)


def source_block(bug):
    """Text under the description's Source heading, or '' when absent."""
    description = bug.get("description") or ""
    match = _SOURCE_HEAD.search(description)
    if not match:
        return ""
    rest = description[match.end():]
    nxt = re.search(r"^[#*]{1,3}\s*\w", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def source_repos(bug):
    """Repos named by the Source block, falling back to any repo URL in the description."""
    block = source_block(bug)
    if block:
        found = repos_in(block)
        if found:
            return found
    return repos_in(bug.get("description") or "")


def pr_repos(bug):
    haystack = bug_text(bug) + "\n" + "\n".join(bug.get("links") or [])
    found = [f"{m.group(1)}/{m.group(2)}" for m in _PR_URL.finditer(haystack)]
    found += [f"{m.group(1)}/{m.group(2)}" for m in _PR_SHORT.finditer(haystack)]
    return _dedupe(found)


def _is_test_repo(name):
    return name.lower().endswith(("-tests", "/opendatahub-tests"))


def pick_code_repo(repos):
    """Prefer the repo that holds the code over a shared test repo."""
    code = [r for r in repos if not _is_test_repo(r)]
    if len(code) == 1:
        return code[0], [r for r in repos if _is_test_repo(r)]
    if code:
        return code[0], [r for r in code[1:] if _is_test_repo(r)] + [
            r for r in repos if _is_test_repo(r)
        ]
    return (repos[0] if repos else None), [r for r in repos[1:]]


def classify(bug):
    """Tag the ticket: product defect, auto-filed test failure, excluded CVE, open, or not a Bug.

    Only Bug tickets are analysed. A Task, Story or Epic has no failure mode to reproduce, and
    RHAI blocker queues carry a lot of them (build work, release steps, CVE housekeeping).

    Only closed bugs are analysed. An open Blocker has not been fixed, so nothing has been
    regressed yet — asking whether a test would catch its return is premature, and a COVERED
    verdict on one would be misleading.

    A ticket with no recorded issue type or status is still analysed: missing data is not
    evidence that it is not a closed Bug, and the collection step is required to record both.
    """
    summary = (bug.get("summary") or "").strip()
    labels = [label.lower() for label in (bug.get("labels") or [])]
    issue_type = (bug.get("issuetype") or "").strip()
    status = (bug.get("status") or "").strip()

    if issue_type and issue_type.lower() != "bug":
        return {
            "kind": "not_a_bug",
            "reason": f"issue type is {issue_type}, not Bug",
            "issuetype": issue_type,
        }
    if status and status.lower() not in RESOLVED_STATUSES:
        return {
            "kind": "open",
            "reason": f"status is {status} — not yet fixed, so recurrence does not apply",
            "status": status,
        }
    for kind, pattern in NOISE_PATTERNS:
        if pattern.search(summary):
            return {"kind": "noise", "reason": f"matches {kind} pattern", "noise": kind}
    if TEST_FAILURE.match(summary):
        return {
            "kind": "test_failure",
            "reason": "auto-filed from a failing E2E test",
            "tfa": {
                k.lower(): v.strip().strip("*").strip()
                for k, v in TFA_FIELDS.findall(bug.get("description") or "")
            },
        }
    tfa = [label for label in labels if label.startswith("tfa-")]
    return {"kind": "product", "reason": "", "tfa": tfa}


def _result(status, reason, profile=None, repo=None, signal=None, confidence=None,
            candidates=None, guest=None):
    return {
        "status": status,
        "reason": reason,
        "team": profile["team"] if profile else None,
        "repo": repo,
        "guest_repos": guest or [],
        "signal": signal,
        "confidence": confidence,
        "candidates": candidates or [],
    }


def _profile_repos(profile):
    return [r["name"] for r in profile["repos"]]


def trace(bug, profiles, override=None):
    """Resolve one bug. Component and kind are always populated."""
    components = bug.get("components") or []
    kind = classify(bug)

    def attach(result):
        result["component"] = components[0] if components else None
        result["components"] = components
        result["kind"] = kind["kind"]
        result["kind_reason"] = kind.get("reason", "")
        result["tfa"] = kind.get("tfa") or {}
        result["filed_by"] = filed_by(bug)
        return result

    if override:
        profile = None
        for candidate in profiles:
            if override.lower() in [r.lower() for r in _profile_repos(candidate)]:
                profile = candidate
                break
        if profile or not profiles:
            return attach(_result(
                "resolved" if profile else "resolved_unprofiled",
                "explicit override", profile, override, "override", "high",
            ))
        return attach(_result(
            "no_profile", f"--repo {override} is not listed in any profile", candidates=[override]
        ))

    by_repo = {}
    for profile in profiles:
        for name in _profile_repos(profile):
            by_repo.setdefault(name.lower(), []).append(profile)

    # 2. the Source block — the strongest signal on RHAI tickets
    from_source = source_repos(bug)
    if from_source:
        repo, guest = pick_code_repo(from_source)
        owners = by_repo.get(repo.lower(), [])
        if len(owners) > 1:
            return attach(_result(
                "ambiguous", "Source names a repo owned by several profiles",
                candidates=[p["team"] for p in owners],
            ))
        profile = owners[0] if owners else None
        return attach(_result(
            "resolved" if profile else "resolved_unprofiled",
            "repository named in the description's Source block",
            profile, repo, "source_block", "high", candidates=from_source, guest=guest,
        ))

    # 3. fix PR
    found = pr_repos(bug)
    if not profiles:
        if found:
            repo, guest = pick_code_repo(found)
            return attach(_result(
                "resolved_unprofiled",
                "fix PR reference (census mode)" if len(found) == 1
                else "fix references name several repos; first used (census mode)",
                None, repo, "fix_pr", "high" if len(found) == 1 else "medium",
                candidates=found, guest=guest,
            ))
        if components:
            return attach(_result(
                "component_only",
                "no repository named on the ticket; component known, repo unknown",
            ))
        return attach(_result(
            "unknown", "no Source block, no fix PR, no profiles to fall back on"
        ))

    in_profile = [name for name in found if name.lower() in by_repo]
    if len(in_profile) > 1:
        return attach(_result(
            "ambiguous",
            "fix PRs point at more than one profiled repo: " + ", ".join(in_profile),
            candidates=in_profile,
        ))
    if len(in_profile) == 1:
        profile = by_repo[in_profile[0].lower()][0]
        return attach(_result(
            "resolved", "fix PR reference", profile, in_profile[0], "fix_pr", "high"
        ))

    # 4. the ticket's components, in Jira's order. The first one is the owning component, so a
    # ticket carrying Dashboard *and* Platform resolves to Dashboard, not to "ambiguous".
    for component in components:
        hits = [
            p for p in profiles
            if component.lower() in [x.lower() for x in p["jira_components"]]
        ]
        if len(hits) == 1:
            profile = hits[0]
            result = attach(_result(
                "resolved", f"issue component '{component}' matched the registry",
                profile, _profile_repos(profile)[0], "jira_component", "medium",
            ))
            # Group by the component that owns the repo, not by whichever Jira lists first:
            # a ticket filed under DevOps *and* MLflow belongs with MLflow's numbers.
            result["component"] = component
            return result
        if len(hits) > 1:
            return attach(_result(
                "ambiguous",
                f"component '{component}' matches several registry entries: "
                + ", ".join(p["team"] for p in hits),
                candidates=[r["name"] for p in hits for r in p["repos"]],
            ))

    labels = [label.lower() for label in (bug.get("labels") or [])]
    label_hits = [
        p for p in profiles if any(label in [a.lower() for a in p["area_labels"]] for label in labels)
    ]
    if len(label_hits) == 1:
        profile = label_hits[0]
        return attach(_result(
            "resolved", "area label matched", profile, _profile_repos(profile)[0],
            "area_label", "medium",
        ))

    text = bug_text(bug).lower()
    for key, signal, confidence in (
        ("unique_keywords", "unique_keyword", "low"),
        ("keywords", "keyword", "low"),
    ):
        hits = [p for p in profiles if any(k.lower() in text for k in p[key])]
        if len(hits) == 1:
            profile = hits[0]
            return attach(_result(
                "resolved", f"{signal.replace('_', ' ')} matched", profile,
                _profile_repos(profile)[0], signal, confidence,
            ))
        if len(hits) > 1:
            return attach(_result(
                "ambiguous",
                f"{signal}s match several profiles: " + ", ".join(p["team"] for p in hits),
                candidates=[r["name"] for p in hits for r in p["repos"]],
            ))

    if found or from_source:
        return attach(_result(
            "no_profile",
            "ticket names a repo no profile lists: " + ", ".join(_dedupe(from_source + found)),
            candidates=_dedupe(from_source + found),
        ))
    if components:
        return attach(_result(
            "component_only",
            "no repository named on the ticket; component known, repo unknown",
        ))
    return attach(_result(
        "unknown", "no Source block, no fix PR, no component, no label, no keyword"
    ))


def trace_all(bugs, profiles, override=None):
    return [dict(bug, trace=trace(bug, profiles, override=override)) for bug in bugs]
