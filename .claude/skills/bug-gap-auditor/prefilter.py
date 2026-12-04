"""Narrow each bug to a shortlist of tests worth reading.

This is a ranker, not a judge. A high score means "read this one"; it never means COVERED.
Scores exist so a human can see why a candidate surfaced, and so a false GAP is debuggable.
"""

import re

DOMAIN_NOUNS = (
    "inferenceservice", "modelregistry", "modelcatalog", "servingruntime", "datasciencecluster",
    "datasciencepipelines", "notebook", "workbench", "pipeline", "artifact", "registry",
    "endpoint", "namespace", "clusterrole", "rolebinding", "serviceaccount", "webhook",
    "finalizer", "envoyfilter", "gateway", "subscription", "tenant", "secret", "configmap",
    "deployment", "reconcile", "admission", "rbac", "forbidden", "upgrade", "migration",
)

SCENARIO_VERBS = {
    "fail": ("fail", "fails", "failed", "failure", "forbidden", "denied"),
    "reject": ("reject", "rejects", "rejected", "invalid", "refuse"),
    "missing": ("missing", "absent", "not found", "notfound", "404"),
    "leak": ("leak", "leaks", "oom", "memory", "growth"),
    "stuck": ("stuck", "terminating", "deadlock", "hang", "timeout", "crashloop"),
    "stale": ("stale", "stuck", "not updated", "out of date", "drift"),
    "crash": ("crash", "crashes", "panics", "panic", "restart"),
}

_CAMEL = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")
_API = re.compile(r"/[\w.-]+/[\w./-]*")
_IDENT = re.compile(r"\b[A-Za-z][\w-]*\.[A-Za-z][\w-]*\b")

# A source path named in the ticket, with an optional :line or :start-end suffix.
SOURCE_PATH = re.compile(
    r"[\w][\w./-]*\.(?:go|py|ts|tsx|js|jsx|yaml|yml|json|sh|md)(?::\d+(?:-\d+)?)?"
)

SOURCE_EXTS = (".go", ".py", ".ts", ".tsx", ".js", ".jsx", ".yaml", ".yml", ".json", ".sh")


def entities(bug):
    text = " ".join(filter(None, [bug.get("summary"), bug.get("description")]))
    found = set()
    for pattern in (_CAMEL, _API, _IDENT):
        found.update(m.group(0) for m in pattern.finditer(text))
    low = text.lower()
    for noun in DOMAIN_NOUNS:
        if noun in low:
            found.add(noun)
    return sorted({e for e in found if len(e) > 3}, key=len, reverse=True)[:20]


def scenario_keywords(bug):
    text = " ".join(filter(None, [bug.get("summary"), bug.get("description")])).lower()
    found = set()
    for base, variants in SCENARIO_VERBS.items():
        if any(variant in text for variant in variants):
            found.update(variants)
    return sorted(found)


def source_paths(bug):
    """Files the ticket names, e.g. backend/src/utils/proxy.ts or manifests/base/networkpolicy.yaml.

    These are the strongest signal available: a bug that names the file it broke usually has a
    test next to that file. Keyword matching cannot see this. Files the fix PR changed
    (`fix_files`, from pr_files.enrich) are appended when the ticket names nothing itself: a
    vague ticket plus a fix PR still yields the file that broke.
    """
    text = " ".join(filter(None, [bug.get("summary"), bug.get("description")]))
    found = []
    for match in SOURCE_PATH.finditer(text):
        raw = match.group(0)
        raw = re.sub(r":\d+(?:-\d+)?$", "", raw).lstrip("./")
        if "/" not in raw and not raw.endswith(SOURCE_EXTS):
            continue
        if len(raw) < 6:
            continue
        if raw.lower() not in [f.lower() for f in found]:
            found.append(raw)
    for path in bug.get("fix_files") or []:
        if path and path.lower() not in [f.lower() for f in found]:
            found.append(path)
    return found


def _stem(path):
    base = path.rsplit("/", 1)[-1]
    for suffix in (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.js", ".spec.js",
                   ".cy.ts", ".cy.js"):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
            break
    if "." in base:
        base = base.rsplit(".", 1)[0]
    if base.endswith("_test"):
        base = base[: -len("_test")]
    return base.lower()


def _dir(path):
    directory = path.rsplit("/", 1)[0].lower() if "/" in path else ""
    # A test in __tests__ or tests/ is still the test for the code above it.
    for suffix in ("/__tests__", "/tests", "/test", "/spec"):
        if directory.endswith(suffix):
            directory = directory[: -len(suffix)]
            break
    return directory


def sibling_match(test_file_path, source_path):
    """How strongly a test file looks like the test for a named source file.

    Returns (score, reason) or (0, ""). A stem match inside the same directory is near-proof;
    a stem match anywhere is still much better evidence than keyword overlap.
    """
    test_stem = _stem(test_file_path)
    src_stem = _stem(source_path)
    if not src_stem or len(src_stem) < 4:
        return 0, ""
    same_dir = _dir(test_file_path) == _dir(source_path)
    stem_hit = src_stem in test_stem or test_stem in src_stem
    if stem_hit and same_dir:
        return 110.0, f"sibling test for {source_path}"
    if stem_hit:
        return 80.0, f"test named after {source_path}"
    if same_dir:
        return 50.0, f"test in the same directory as {source_path}"
    return 0, ""


def _score(haystack, ents, scenarios, assertion_count):
    entity_hits = [e for e in ents if e.lower() in haystack]
    scenario_hits = [s for s in scenarios if s in haystack]
    # Assertions alone are not evidence of relevance: every test in the repo has them.
    # Without an entity or scenario hit this candidate is noise, whatever its assertions.
    if not entity_hits and not scenario_hits:
        return 0.0, [], []
    entity_score = 30.0 * min(len(entity_hits), 3) / 3
    scenario_score = 30.0 * min(len(scenario_hits), 2) / 2
    assertion_score = 40.0 if assertion_count else 0.0
    return round(entity_score + scenario_score + assertion_score, 1), entity_hits, scenario_hits


def candidates_for(bug, inventory, top=5):
    ents = entities(bug)
    scenarios = scenario_keywords(bug)
    sources = source_paths(bug)
    scored = []
    seen = set()
    for test_file in inventory.get("files", []):
        best_sibling, sibling_reason = 0.0, ""
        for source in sources:
            score, reason = sibling_match(test_file["path"], source)
            if score > best_sibling:
                best_sibling, sibling_reason = score, reason
        if best_sibling and not test_file.get("tests"):
            # The file is the right file, but its tests could not be parsed. Surface the file
            # anyway so the judge can read it; a parsing gap must not read as a GAP verdict.
            key = (test_file["path"], 0)
            if key not in seen:
                seen.add(key)
                scored.append({
                    "repo": inventory.get("repo"),
                    "path": test_file["path"],
                    "line": 1,
                    "name": "(file not parsed — read it directly)",
                    "framework": test_file.get("framework"),
                    "level": test_file.get("level"),
                    "score": best_sibling,
                    "via": "sibling_test",
                    "why": sibling_reason + "; test blocks not parsed",
                    "entity_hits": [],
                    "scenario_hits": [],
                    "assertion_count": 0,
                    "assertions": [],
                })
        for test in test_file.get("tests", []):
            key = (test_file["path"], test["line"])
            if key in seen:
                continue
            if best_sibling:
                # A test named for the file the ticket names needs no keyword evidence.
                seen.add(key)
                scored.append({
                    "repo": inventory.get("repo"),
                    "path": test_file["path"],
                    "line": test["line"],
                    "name": test["name"],
                    "framework": test_file.get("framework"),
                    "level": test_file.get("level"),
                    "score": best_sibling,
                    "via": "sibling_test",
                    "why": sibling_reason,
                    "entity_hits": [],
                    "scenario_hits": [],
                    "assertion_count": len(test.get("assertions", [])),
                    "assertions": test.get("assertions", [])[:3],
                })
                continue
            haystack = " ".join([
                test_file["path"], test["name"], " ".join(test.get("assertions", [])),
            ]).lower()
            score, entity_hits, scenario_hits = _score(
                haystack, ents, scenarios, len(test.get("assertions", []))
            )
            if score <= 0:
                continue
            seen.add(key)
            scored.append({
                "repo": inventory.get("repo"),
                "path": test_file["path"],
                "line": test["line"],
                "name": test["name"],
                "framework": test_file.get("framework"),
                "level": test_file.get("level"),
                "score": score,
                "via": "keyword",
                "why": "",
                "entity_hits": entity_hits[:5],
                "scenario_hits": scenario_hits[:5],
                "assertion_count": len(test.get("assertions", [])),
                "assertions": test.get("assertions", [])[:3],
            })
    scored.sort(key=lambda c: (-c["score"], c["path"], c["line"]))
    # One matching file must not fill the shortlist: a bug that names several files needs its
    # other candidates visible, not three variants from the first file that matched.
    capped, per_path = [], {}
    for candidate in scored:
        used = per_path.get(candidate["path"], 0)
        if used >= 2:
            continue
        per_path[candidate["path"]] = used + 1
        capped.append(candidate)
        if len(capped) >= top:
            break
    return {
        "key": bug.get("key"),
        "entities": ents,
        "scenarios": scenarios,
        "source_paths": sources,
        "candidates": capped,
    }


RESOLVED_STATES = ("resolved", "resolved_unprofiled")


def prefilter_all(traced_bugs, inventories, top=5):
    by_repo = {inv.get("repo", "").lower(): inv for inv in inventories}
    out = []
    for bug in traced_bugs:
        trace = bug.get("trace") or {}
        repo = (trace.get("repo") or "").lower()
        inventory = by_repo.get(repo)
        if trace.get("kind") in ("noise", "not_a_bug", "open"):
            out.append({
                "key": bug.get("key"),
                "entities": entities(bug),
                "scenarios": scenario_keywords(bug),
                "candidates": [],
                "skipped": f"{trace.get('kind')}: {trace.get('kind_reason') or 'not analysable'}",
            })
            continue
        if trace.get("status") not in RESOLVED_STATES or inventory is None:
            out.append({
                "key": bug.get("key"),
                "entities": entities(bug),
                "scenarios": scenario_keywords(bug),
                "source_paths": source_paths(bug),
                "candidates": [],
                "skipped": trace.get("reason") or "no inventory",
            })
            continue
        result = candidates_for(bug, inventory, top=top)
        result["revision"] = inventory.get("revision")
        out.append(result)
    return out
