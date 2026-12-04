"""Inventory the tests in a repository, keyed by git revision.

Output is evidence for the judge: for each test file, its framework, its level, and per test
its name, line, and assertion lines. Nothing here decides coverage.

Cached under .bug-gap-auditor/cache/inventory/<org>__<repo>__<sha>.json.
"""

import json
import os
import re
import subprocess
from pathlib import Path

SKIP_DIRS = {
    ".git", "node_modules", "vendor", "dist", "build", "_output", ".venv", "venv",
    "__pycache__", ".tox", ".idea", ".next", ".cache", "coverage", "site-packages",
    # Agent and CI tooling that lives in the repo: real tests, but not the component's
    # product coverage. Including them produces confidently wrong candidates.
    ".claude", ".fullsend", ".github",
}

TEST_NAME_RE = re.compile(
    r"(^test_.*\.py$)|(.*_test\.go$)|(.*\.(test|spec)\.(js|jsx|ts|tsx)$)|(.*\.cy\.(js|ts)$)"
)

ASSERT_TOKENS = (
    "assert", "expect(", ".should(", "should(", "require.", "t.error", "t.fatal",
    "xunit.assert", "assertthat", "pytest.raises", "toequal", "tobetrue", "tomatch",
)

# (pattern, group holding the test name)
BLOCK_PATTERNS = [
    (re.compile(r"^[ \t]*(?:it|test|specify)\s*\(\s*(['\"`])(.+?)\1", re.M), 2),
    # Ginkgo/Gomega: It("...", func() {...}) and Specify(...). Without these a Ginkgo repo
    # inventories as zero tests, which silently hides the file a ticket names.
    (re.compile(r"^[ \t]*(?:It|Specify)\s*\(\s*(['\"`])(.+?)\1", re.M), 2),
    (re.compile(r"^[ \t]*(?:async\s+)?def\s+(test\w*)\s*\(", re.M), 1),
    (re.compile(r"^func\s+(Test\w+)\s*\(", re.M), 1),
]

CODE_EXT = {".go", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".rb", ".rs"}

MAX_ASSERTIONS_PER_TEST = 25


def refresh_repo(repo, enabled=True):
    """Fetch and hard-reset the clone to its upstream so a rerun sees current code.

    Returns (ok, message). A repo with no upstream — a fixture, a detached checkout, or a
    local-only clone — is left as-is and reported as ok. Refresh is best effort and never
    fatal: if the network is down the run continues on the checkout it has.
    """
    if not enabled:
        return True, "refresh disabled"
    repo = str(repo)
    try:
        upstream = subprocess.run(
            ["git", "-C", repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            capture_output=True, text=True)
        if upstream.returncode != 0:
            return True, "no upstream; using current checkout"
        fetched = subprocess.run(
            ["git", "-C", repo, "fetch", "--depth", "1", "origin"],
            capture_output=True, text=True)
        if fetched.returncode != 0:
            detail = (fetched.stderr.strip().splitlines() or [""])[-1][:180]
            return False, f"fetch failed: {detail}"
        reset = subprocess.run(
            ["git", "-C", repo, "reset", "--hard", "@{u}"],
            capture_output=True, text=True)
        if reset.returncode != 0:
            detail = (reset.stderr.strip().splitlines() or [""])[-1][:180]
            return False, f"reset failed: {detail}"
        return True, "refreshed"
    except Exception as exc:  # noqa: BLE001 - refresh must never fail the run
        return False, str(exc)


def git_revision(repo):
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return "unknown"


def detect_framework(path, content):
    name = path.name
    head = content[:4000]
    lower = head.lower()
    if name.endswith("_test.go"):
        if "ginkgo" in lower or "gomega" in lower:
            return "ginkgo"
        return "go"
    if name.endswith(".cy.ts") or name.endswith(".cy.js"):
        return "cypress"
    if name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.js", ".spec.js")):
        if "cy." in head:
            return "cypress"
        return "jest"
    if name.endswith(".py"):
        if "pytest" in lower or "def test_" in head:
            return "pytest"
        return "python"
    return "unknown"


def detect_level(path, framework):
    parts = [p.lower() for p in path.parts]
    joined = "/".join(parts)
    if framework == "cypress" or "e2e" in parts:
        return "e2e"
    if "integration" in joined or "envtest" in joined:
        return "integration"
    if "contract" in joined:
        return "contract"
    if "__tests__" in joined or framework == "jest":
        return "component"
    return "unit"


def _assertions_in(block):
    found = []
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "*")):
            continue
        low = stripped.lower()
        if any(token in low for token in ASSERT_TOKENS):
            found.append(stripped)
            if len(found) >= MAX_ASSERTIONS_PER_TEST:
                break
    return found


def extract_tests(path, content, framework):
    """Split the file into test blocks by the language's declaration syntax."""
    matches = []
    for pattern, name_group in BLOCK_PATTERNS:
        for match in pattern.finditer(content):
            matches.append((match.start(), match.group(name_group)))
    if not matches:
        return []
    matches.sort()
    tests = []
    for index, (start, name) in enumerate(matches):
        end = matches[index + 1][0] if index + 1 < len(matches) else len(content)
        block = content[start:end]
        line = content.count("\n", 0, start) + 1
        tests.append({
            "name": name.strip(),
            "line": line,
            "assertions": _assertions_in(block),
        })
    return tests


def inventory(repo, repo_name=None):
    repo = Path(repo).resolve()
    if not repo.is_dir():
        raise FileNotFoundError(f"repo not found: {repo}")
    revision = git_revision(repo)
    files = []
    for root, dirs, names in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".git")]
        for name in names:
            path = Path(root) / name
            suffix = path.suffix.lower()
            if suffix not in CODE_EXT:
                continue
            if not TEST_NAME_RE.match(name):
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            relative = path.relative_to(repo)
            framework = detect_framework(path, content)
            files.append({
                "path": str(relative),
                "framework": framework,
                "level": detect_level(relative, framework),
                "tests": extract_tests(path, content, framework),
            })
    files.sort(key=lambda f: f["path"])
    return {
        "repo": repo_name or repo.name,
        "revision": revision,
        "test_file_count": len(files),
        "test_count": sum(len(f["tests"]) for f in files),
        "files": files,
    }


def cache_path(cache_dir, repo_name, revision):
    safe = repo_name.replace("/", "__")
    return Path(cache_dir) / f"{safe}__{revision}.json"


def inventory_cached(repo, repo_name, cache_dir):
    """Reuse an inventory when the revision matches; otherwise write a fresh one."""
    repo = Path(repo)
    revision = git_revision(repo)
    if revision != "unknown":
        cached = cache_path(cache_dir, repo_name, revision)
        if cached.is_file():
            data = json.loads(cached.read_text(encoding="utf-8"))
            data["from_cache"] = True
            return data
    data = inventory(repo, repo_name)
    data["from_cache"] = False
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    if data["revision"] != "unknown":
        cache_path(cache_dir, repo_name, data["revision"]).write_text(
            json.dumps(data, indent=2), encoding="utf-8"
        )
    return data
