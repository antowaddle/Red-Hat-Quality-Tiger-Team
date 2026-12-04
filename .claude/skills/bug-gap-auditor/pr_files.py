"""Read the files a fix PR changed.

A closed bug usually links its fix. The repo was already being read out of that URL; the
files inside the PR are the better signal, because the file the fix touched is the file the
bug lives in, and its test sits next to it. A ticket that names no source path of its own
gets a real shortlist from here instead of falling back to keyword matching.

Network access goes through `runner`, which is injected so tests never call `gh`.

    python3 cli.py pr-files --bugs "$RUN/traced.json" --out "$RUN/traced.json"
"""

import json
import re
import subprocess
from pathlib import Path

_PR_URL = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")

# Extensions a fix can plausibly touch that would sit next to a test.
SOURCE_EXTS = (
    ".go", ".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".kt",
    ".yaml", ".yml", ".json", ".sh", ".rs", ".rb",
)

# Bookkeeping that comes along with every PR and says nothing about behaviour.
NOISE = re.compile(
    r"(^|/)(changelog|license|contributing|codeowners|readme)[^/]*$"
    r"|package-lock\.json$|yarn\.lock$|go\.sum$|poetry\.lock$"
    r"|(^|/)\.github/|(^|/)vendor/|(^|/)node_modules/",
    re.I,
)


def pr_urls(bug):
    """Every PR URL the ticket mentions, in the order it mentions them, deduplicated."""
    haystack = "\n".join(filter(None, [
        bug.get("description"),
        " ".join(bug.get("comments") or []),
        " ".join(bug.get("links") or []),
    ]))
    found = []
    for match in _PR_URL.finditer(haystack):
        url = match.group(0).rstrip(".,);")
        if url not in found:
            found.append(url)
    return found


def is_source(path):
    """A path worth using as a sibling-test anchor."""
    if not path or NOISE.search(path):
        return False
    return path.lower().endswith(SOURCE_EXTS)


def gh_runner(url):
    """Ask gh for the files in a PR. Raises on any failure; callers degrade to a warning."""
    step = subprocess.run(
        ["gh", "pr", "view", url, "--json", "files,state,mergedAt"],
        capture_output=True, text=True, timeout=60,
    )
    if step.returncode != 0:
        raise RuntimeError(step.stderr.strip() or f"gh exited {step.returncode}")
    data = json.loads(step.stdout)
    return {
        "state": data.get("state"),
        "merged_at": data.get("mergedAt"),
        "files": [f.get("path") for f in (data.get("files") or []) if f.get("path")],
    }


def _cached(url, cache, runner):
    if url in cache:
        return cache[url], True
    result = runner(url)
    cache[url] = result
    return result, False


def enrich(bugs, cache_path=None, max_prs=3, max_files=100, runner=None):
    """Attach `fix_files` and `fix_prs` to each bug. Never raises on a network failure.

    Returns (bugs, summary) where summary counts what happened, so the caller can say so
    instead of silently producing a weaker run.
    """
    runner = runner or gh_runner
    cache = {}
    if cache_path and Path(cache_path).is_file():
        try:
            cache = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}

    summary = {"bugs_with_pr": 0, "prs_read": 0, "prs_failed": 0,
               "bugs_with_files": 0, "cached": 0}
    dirty = False

    for bug in bugs:
        urls = pr_urls(bug)[:max_prs]
        if not urls:
            continue
        summary["bugs_with_pr"] += 1
        files, prs, failures = [], [], []
        for url in urls:
            try:
                result, hit = _cached(url, cache, runner)
            except Exception as error:  # noqa: BLE001 - any gh failure is a degraded run
                failures.append({"url": url, "error": str(error)[:200]})
                summary["prs_failed"] += 1
                continue
            if hit:
                summary["cached"] += 1
            else:
                dirty = True
                summary["prs_read"] += 1
            prs.append({"url": url, "state": result.get("state"),
                        "merged_at": result.get("merged_at")})
            for path in result.get("files") or []:
                if is_source(path) and path not in files:
                    files.append(path)

        if files:
            bug["fix_files"] = files[:max_files]
            summary["bugs_with_files"] += 1
        bug["fix_prs"] = prs
        if failures:
            bug["fix_pr_errors"] = failures

    if cache_path and dirty:
        path = Path(cache_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=2), encoding="utf-8")

    return bugs, summary
