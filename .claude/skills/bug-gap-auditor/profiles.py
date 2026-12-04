"""Load the component registry.

One file, `profiles/components.json`, holds every component the skill can map to a repo:

    {"entries": [
       {"component": "AI Core Dashboard", "team": "dashboard",
        "repos": ["opendatahub-io/odh-dashboard"],
        "guest_tests": ["opendatahub-io/opendatahub-tests"]}
    ]}

Each entry carries its **own** repos, which is the thing that cannot be shared: a component's
bugs must be searched in the component's code. An entry with no repos is dropped — it would
only ever produce a wrong answer, never a right one.

Legacy per-team Markdown profiles (`profiles/<team>.md`) are still read so an existing checkout
keeps working, and are converted to the same entry shape.
"""

import json
import re
from pathlib import Path

REGISTRY_FILENAME = "components.json"
_FENCE = re.compile(r"```json\s*\n(.*?)\n```", re.S)


class ProfileError(Exception):
    pass


def _normalise_repos(repos, source):
    out = []
    for repo in repos or []:
        if isinstance(repo, str):
            name, role, guest = repo, "fix", []
        else:
            name = repo.get("name")
            role = repo.get("role", "fix")
            guest = repo.get("guest_tests") or []
        if not name or "/" not in name:
            raise ProfileError(f"{source}: repo entry needs 'name' as org/repo")
        out.append({"name": name.strip(), "role": role, "guest_tests": guest})
    return out


def _entry(component, repos, *, team=None, area_labels=None, keywords=None,
           unique_keywords=None, source="", last_verified=None, notes=""):
    """One profile-shaped record. trace() consumes these, one component at a time."""
    return {
        "team": team or (component or "").strip().lower() or "(unmapped)",
        "jira_components": [component] if component else [],
        "area_labels": area_labels or [],
        "keywords": keywords or [],
        "unique_keywords": unique_keywords or [],
        "repos": repos,
        "source": source,
        "last_verified": last_verified,
        "notes": notes,
    }


def _from_mappings(rows, path):
    """quality-repo-analysis's repo_mappings.json: one row per repo, keyed by Jira component.

    That file already answers the question this skill asks first — which repository does this
    Jira component live in — so it is read directly instead of kept in a second registry.
    """
    grouped = {}
    for row in rows:
        component = (row.get("jira_component") or "").strip()
        repo = (row.get("repo") or "").strip()
        if not component or "/" not in repo:
            continue
        grouped.setdefault(component, [])
        if repo not in [name for name, _ in grouped[component]]:
            # tier (upstream/downstream) is carried in role so a run can prefer the repo that
            # ships the product over the upstream project it vendors.
            grouped[component].append((repo, (row.get("tier") or row.get("role") or "fix")))

    entries = []
    for component, repos in grouped.items():
        entries.append(_entry(
            component,
            [{"name": name, "role": role, "guest_tests": []} for name, role in repos],
            team=component.lower(),
            source=str(path),
            notes="derived from repo_mappings.json",
        ))
    if not entries:
        raise ProfileError(f"{path}: no mapping row has both a repo and a jira_component")
    return entries


def load_registry(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProfileError(f"{path}: invalid JSON: {exc}") from exc
    if isinstance(data.get("mappings"), list) and "entries" not in data:
        return _from_mappings(data["mappings"], path)
    raw = data.get("entries")
    if not isinstance(raw, list) or not raw:
        raise ProfileError(f"{path}: needs a non-empty 'entries' list (or a 'mappings' list)")

    entries, skipped = [], []
    for item in raw:
        component = (item.get("component") or "").strip()
        if not component:
            raise ProfileError(f"{path}: every entry needs a 'component'")
        repos = _normalise_repos(item.get("repos"), path)
        if not repos:
            # Declared but unmapped. Kept out of the index rather than silently resolving
            # every bug for that component somewhere wrong.
            skipped.append(component)
            continue
        entries.append(_entry(
            component, repos,
            team=item.get("team"),
            area_labels=item.get("area_labels"),
            keywords=item.get("keywords"),
            unique_keywords=item.get("unique_keywords"),
            source=str(path),
            last_verified=item.get("last_verified"),
            notes=item.get("notes", ""),
        ))
    if not entries:
        raise ProfileError(
            f"{path}: no entry has repos; unmapped components: {', '.join(skipped)}"
        )
    return entries


def load_profile(path):
    """Legacy single-team Markdown profile: one fenced JSON block."""
    path = Path(path)
    match = _FENCE.search(path.read_text(encoding="utf-8"))
    if not match:
        raise ProfileError(f"{path}: no ```json block found")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ProfileError(f"{path}: invalid JSON block: {exc}") from exc
    repos = _normalise_repos(data.get("repos"), path)
    entries = []
    for component in data.get("jira_components") or [data.get("team")]:
        if not component:
            continue
        entries.append(_entry(
            component, repos,
            team=data.get("team"),
            area_labels=data.get("area_labels"),
            keywords=data.get("keywords"),
            unique_keywords=data.get("unique_keywords"),
            source=str(path),
            last_verified=data.get("last_verified"),
            notes=data.get("notes", ""),
        ))
    if not entries:
        raise ProfileError(f"{path}: no jira_components to key on")
    return entries


def load_profiles(path):
    """Entries for tracing. Accepts the registry file, a directory, or nothing."""
    path = Path(path) if path else None
    if path is None or not path.exists():
        return []
    if path.is_file():
        return load_registry(path)
    registry = path / REGISTRY_FILENAME
    if registry.is_file():
        return load_registry(registry)
    entries = []
    for md in sorted(path.glob("*.md")):
        if md.name.startswith("_"):
            continue
        entries.extend(load_profile(md))
    return entries
