"""Render a coverage report from verdict records.

The records JSON is the source of truth; HTML and Markdown are views of it. Nothing here
re-decides a verdict — it counts, formats, and escapes.
"""

import html
import json
import re
from datetime import datetime, timezone

VERDICTS = ("COVERED", "PARTIAL", "GAP", "NOT TESTABLE", "OBSOLETE", "UNKNOWN")
JIRA_HOSTS = ("issues.redhat.com", "redhat.atlassian.net")
DEFAULT_JIRA = "https://issues.redhat.com"

_SAFE_REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
_SAFE_PATH = re.compile(r"^[\w./-]+$")


def _ismd(text):
    if text is None:
        return ""
    return str(text).replace("\n", " ")


def _esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def load_records(path):
    data = json.loads(open(path, encoding="utf-8").read())
    if isinstance(data, list):
        return {"bugs": data}
    data.setdefault("bugs", [])
    return data


def _jira_url(base, key):
    base = (base or DEFAULT_JIRA).rstrip("/")
    if not base.startswith("https://"):
        base = DEFAULT_JIRA
    host = base.split("//", 1)[1].split("/", 1)[0]
    if host not in JIRA_HOSTS:
        base = DEFAULT_JIRA
    return f"{base}/browse/{key}"


def rollup(records):
    counts = {v: 0 for v in VERDICTS}
    teams = {}
    components = {}
    for bug in records:
        verdict = str(bug.get("verdict") or "UNKNOWN").upper()
        if verdict not in counts:
            verdict = "UNKNOWN"
        counts[verdict] += 1
        team = bug.get("team") or "unresolved"
        teams.setdefault(team, {v: 0 for v in VERDICTS})
        teams[team][verdict] += 1
        component = bug.get("component") or "(no component)"
        components.setdefault(component, {v: 0 for v in VERDICTS})
        components[component][verdict] += 1

    total = len(records)
    known = total - counts["UNKNOWN"]
    judged = total - counts["NOT TESTABLE"]
    decided = counts["COVERED"] + counts["PARTIAL"] + counts["GAP"]
    checked = sum(
        1 for b in records
        if b.get("reviewed_by") and not b.get("review_stale")
    )
    # Only gap claims are put to a reviewer: "you have no test for this" is the claim a team
    # acts on. COVERED verdicts are not queued, so they never block the report.
    gaps = [b for b in records if str(b.get("verdict", "")).upper() == "GAP"]
    gaps_checked = sum(1 for b in gaps if b.get("reviewed_by") and not b.get("review_stale"))
    unchecked_claims = len(gaps) - gaps_checked
    outside_profile = sum(
        1 for b in records
        if str(b.get("verdict", "")).upper() == "UNKNOWN"
        and b.get("reason_code") == "repo_outside_profile"
    )
    return {
        "total": total,
        "counts": counts,
        "teams": teams,
        "components": components,
        # Coverage is a share of the bugs that actually got a verdict. NOT TESTABLE and
        # UNKNOWN are not evidence either way; including them makes everything look uncovered.
        "covered_pct_of_decided": round(100.0 * counts["COVERED"] / decided, 1) if decided else None,
        "decided": decided,
        "judged": judged,
        "excluded": counts["NOT TESTABLE"],
        "covered_pct_of_known": round(100.0 * counts["COVERED"] / known, 1) if known else None,
        "reviewed": checked,
        "gaps": len(gaps),
        "gaps_checked": gaps_checked,
        "unchecked_claims": unchecked_claims,
        "outside_profile": outside_profile,
    }


def exclusion_groups(data):
    """Excluded populations, as a list of {reason, count, keys}. Tolerates a single dict."""
    raw = data.get("excluded")
    if not raw:
        return []
    groups = raw if isinstance(raw, list) else [raw]
    return [g for g in groups if g]


def split_records(records):
    """Judged bugs first, not-testable housekeeping collapsed into a count."""
    judged, excluded = [], []
    for bug in records:
        verdict = str(bug.get("verdict") or "UNKNOWN").upper()
        (excluded if verdict == "NOT TESTABLE" else judged).append(bug)
    return judged, excluded


def source_url(repo, revision, path, line=None):
    """A GitHub link to the cited file, or None when anything looks unsafe."""
    if not (repo and path) or not _SAFE_REPO.match(repo) or not _SAFE_PATH.match(path):
        return None
    ref = revision if revision and revision != "unknown" else "HEAD"
    url = f"https://github.com/{repo}/blob/{ref}/{path.lstrip('/')}"
    return f"{url}#L{line}" if line else url


def location(bug):
    path = bug.get("test_path")
    if not path:
        return ""
    line = bug.get("test_line")
    return f"{path}:{line}" if line else path


def detector_html(bug):
    value = bug.get("detector")
    return f'<div class="assert">Detected by {_esc(value)}</div>' if value else ""


def detector_markdown(bug):
    value = bug.get("detector")
    return f" <br>_Detected by {_ismd(value)}_" if value else ""


def filed_by_html(bug):
    info = bug.get("filed_by") or {}
    reporter, origin = info.get("reporter"), info.get("origin")
    if not reporter and not origin:
        return ""
    parts = [f"filed by {_esc(reporter)}" if reporter else "filed"]
    if origin:
        parts.append(f"via {_esc(origin)}")
    return f'<div class="assert">{" ".join(parts)}</div>'


def filed_by_markdown(bug):
    info = bug.get("filed_by") or {}
    reporter, origin = info.get("reporter"), info.get("origin")
    if not reporter and not origin:
        return ""
    text = f"filed by {_ismd(reporter)}" if reporter else "filed"
    if origin:
        text += f" via {_ismd(origin)}"
    return f" <br>_{text}_"


def fix_url(bug):
    """Where the suggested fix belongs, as a repository URL, when a path is recorded.

    A path ending in '/' is a directory, which GitHub serves under /tree/, not /blob/.
    """
    path = bug.get("fix_path")
    repo = bug.get("repo")
    if not path or not repo:
        return None
    ref = bug.get("revision") or "main"
    kind = "tree" if path.endswith("/") else "blob"
    return f"https://github.com/{repo}/{kind}/{ref}/{path.rstrip('/')}"


def fix_label(bug):
    """Short display name for the fix location: the full path for a directory, else the file name."""
    path = bug.get("fix_path") or ""
    if path.endswith("/"):
        return path.rstrip("/") + "/"
    return path.split("/")[-1]


def fix_prefix(bug):
    """Wording before the fix link: a directory means the test goes there."""
    return "in " if (bug.get("fix_path") or "").endswith("/") else ""


def suggestion_markdown(bug):
    value = bug.get("suggestion")
    if not value:
        return ""
    text = f" <br>**Suggested fix:** {_ismd(value)}"
    url = fix_url(bug)
    if url:
        text += f" — {fix_prefix(bug)}[{fix_label(bug)}]({url})"
    return text


def suggestion_html(bug):
    value = bug.get("suggestion")
    if not value:
        return ""
    link = ""
    url = fix_url(bug)
    if url:
        link = (f' — {fix_prefix(bug)}<a href="{_esc(url)}" target="_blank" rel="noopener"'
                f' title="{_esc(bug["fix_path"])}"><code>{_esc(fix_label(bug))}</code></a>')
    return ('<div style="margin-top:.35rem;padding:.35rem .5rem;background:#eef5ff;'
            'border-left:3px solid #0b5cad"><strong>Suggested fix:</strong> '
            f'{_esc(value)}{link}</div>')


def evidence_markdown(bug):
    """What the verdict rests on, in reading order: the reasoning, then the code.

    A COVERED/PARTIAL shows the assertion that would fail and then where it lives. A GAP has
    no assertion — its evidence is why nothing covers the behaviour, so the reasoning comes
    first and the code that was searched comes after it.
    """
    verdict = str(bug.get("verdict") or "").upper()
    rationale = _ismd(bug.get("rationale"))
    url = source_url(bug.get("repo"), bug.get("revision"), bug.get("test_path"), bug.get("test_line"))
    loc = location(bug)
    where = f"[{loc}]({url})" if (loc and url) else loc

    if verdict == "GAP":
        text = rationale
        if where:
            text += f" <br>_code searched: {where}_"
        return text + suggestion_markdown(bug) + detector_markdown(bug) + filed_by_markdown(bug)
    if verdict in ("COVERED", "PARTIAL"):
        text = f"`{_ismd(bug.get('assertion'))}`" if bug.get("assertion") else rationale
        if where:
            text += f" <br>_in: {where}_"
        return text + suggestion_markdown(bug) + detector_markdown(bug) + filed_by_markdown(bug)
    if where:
        return f"{where}" + suggestion_markdown(bug) + detector_markdown(bug) + filed_by_markdown(bug)
    return rationale[:240] + suggestion_markdown(bug) + detector_markdown(bug) + filed_by_markdown(bug)


def evidence_html(bug):
    verdict = str(bug.get("verdict") or "").upper()
    url = source_url(bug.get("repo"), bug.get("revision"), bug.get("test_path"), bug.get("test_line"))
    loc = location(bug)
    if loc and url:
        where = f'<a href="{_esc(url)}" rel="noreferrer"><code>{_esc(loc)}</code></a>'
    elif loc:
        where = f"<code>{_esc(loc)}</code>"
    else:
        where = ""

    if verdict == "GAP":
        text = f'<div class="why">{_esc(bug.get("rationale"))}</div>'
        if where:
            text += f'<div class="assert">code searched: {where}</div>'
        return text + suggestion_html(bug) + detector_html(bug) + filed_by_html(bug)
    if verdict in ("COVERED", "PARTIAL"):
        text = ""
        if bug.get("assertion"):
            text += f'<div class="assert">{_esc(bug["assertion"])}</div>'
        else:
            text += f'<div class="why">{_esc(bug.get("rationale"))}</div>'
        if where:
            text += f'<div class="assert">in: {where}</div>'
        return text + suggestion_html(bug) + detector_html(bug) + filed_by_html(bug)
    if where:
        return where + suggestion_html(bug) + detector_html(bug) + filed_by_html(bug)
    return _esc((bug.get("rationale") or "")[:240]) + suggestion_html(bug) + detector_html(bug) + filed_by_html(bug)


def render_markdown(data, jira_base=DEFAULT_JIRA):
    records = data["bugs"]
    stats = rollup(records)
    lines = []
    title = data.get("component") or "All components"
    lines.append(f"# Recurrence coverage — {title}")
    lines.append("")
    lines.append(f"Generated: {data.get('generated_at') or datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    if data.get("jql"):
        lines.append(f"JQL: `{data['jql']}`")
    lines.append("")

    counts = stats["counts"]
    judged, excluded = split_records(records)
    groups = exclusion_groups(data)
    excluded_total = sum(g.get("count", 0) for g in groups)
    total = len(records) + excluded_total
    excl_txt = "".join(
        f", {g.get('count', 0)} excluded ({g.get('reason') or 'no reason recorded'})"
        for g in groups
    )
    lines.append(f"**{total} blockers** — {len(records)} analysed{excl_txt}.")
    if stats["covered_pct_of_decided"] is not None:
        lines.append(
            f"Covered: {counts['COVERED']} of {stats['decided']} with a verdict "
            f"({stats['covered_pct_of_decided']}%). "
            f"NOT TESTABLE {counts['NOT TESTABLE']}, UNKNOWN {counts['UNKNOWN']}."
        )
    if data.get("incomplete"):
        issues = data["incomplete"]
        lines.append("")
        lines.append(
            f"> **INCOMPLETE — {len(issues)} problem(s).** This report was rendered with "
            "`--allow-incomplete`; do not read the percentages as a measurement."
        )
        for issue in issues[:10]:
            lines.append(f"> - {issue}")
    if stats["outside_profile"]:
        lines.append("")
        lines.append(
            f"> {stats['outside_profile']} bug(s) could not be assessed because the code lives in "
            "another component's repo — see UNKNOWN rows. If this count keeps appearing, the "
            "Jira component field on those tickets is wrong."
        )
    if stats["unchecked_claims"]:
        lines.append("")
        lines.append(
            f"> **Draft — {stats['unchecked_claims']} of {stats['gaps']} gap claims unchecked.** "
            "A gap says the team has no test; a person confirms it before it is quoted."
        )
    elif stats["gaps"]:
        lines.append("")
        lines.append(f"> All {stats['gaps']} gap claims checked by a reviewer.")
    elif stats["total"]:
        lines.append("")
        lines.append("> No gap claims — nothing to review.")
    else:
        lines.append("")
        lines.append(
            "> Nothing to analyse: every blocker in this population is excluded (see above). "
            "The component may be the wrong one — check whether the work is filed under a "
            "neighbouring component."
        )

    lines.append("")
    lines.append("| Bug | Component | Priority | Team | Repo | Verdict | Evidence | Checked |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for bug in judged:
        evidence = evidence_markdown(bug)
        checked = "—"
        if bug.get("reviewed_by"):
            checked = f"{_ismd(bug['reviewed_by'])}"
            checked += " (stale — re-check)" if bug.get("review_stale") else ""
        lines.append(
            "| {key} | {component} | {pri} | {team} | {repo} | {verdict} | {evidence} | {checked} |".format(
                key=bug.get("key", ""),
                component=bug.get("component") or "—",
                pri=bug.get("priority", ""),
                team=bug.get("team") or "—",
                repo=bug.get("repo") or "—",
                verdict=bug.get("verdict") or "UNKNOWN",
                evidence=evidence.replace("|", "\\|"),
                checked=checked.replace("|", "\\|"),
            )
        )

    lines.append("")
    if excluded:
        lines.append(f"## Not testable after analysis ({len(excluded)})")
        lines.append("")
        lines.append(
            "Analysed and found to have no observable failure mode — build/CI work, image "
            "housekeeping, UX and feature tasks. Not evidence of coverage either way."
        )
        lines.append("")
        lines.append(
            ", ".join(
                f"{b.get('key')} ({(b.get('rationale') or '').rstrip('.')})"
                + (f" — _Suggested fix: {b.get('suggestion')}_" if b.get("suggestion") else "")
                for b in excluded
            )
        )
        lines.append("")
    if stats["components"]:
        lines.append("## By component")
        lines.append("")
        lines.append("| Component | Bugs | " + " | ".join(VERDICTS) + " |")
        lines.append("|---|---|" + "---|" * len(VERDICTS))
        for name, counts_by in sorted(
            stats["components"].items(), key=lambda kv: -sum(kv[1].values())
        ):
            row = " | ".join(str(counts_by[v]) if counts_by[v] else "" for v in VERDICTS)
            lines.append(f"| {_ismd(name)} | {sum(counts_by.values())} | {row} |")
        lines.append("")
    lines.append("## Rationale")
    lines.append("")
    for bug in judged:
        lines.append(f"- **{bug.get('key')}** ({bug.get('verdict', 'UNKNOWN')}): {_ismd(bug.get('rationale'))}")
    lines.append("")
    return "\n".join(lines)


def _badge(verdict):
    colours = {
        "COVERED": "#1a7f37",
        "PARTIAL": "#9a6700",
        "GAP": "#b42318",
        "NOT TESTABLE": "#57606a",
        "OBSOLETE": "#57606a",
        "UNKNOWN": "#6639ba",
    }
    colour = colours.get(verdict, "#57606a")
    return f'<span class="badge" style="--badge:{colour}">{html.escape(verdict)}</span>'


def render_html(data, jira_base=DEFAULT_JIRA):
    records = data["bugs"]
    stats = rollup(records)
    title = data.get("component") or "All components"
    esc = _esc

    def card(verdict):
        count = stats["counts"][verdict]
        body = (
            f'<div class="n">{count}</div>'
            f'<div class="l">{html.escape(verdict.title())}</div>'
        )
        if verdict == "NOT TESTABLE" and count:
            return f'<a class="card linked" href="#not-testable">{body}</a>'
        return f'<div class="card">{body}</div>'

    cards = "".join(card(v) for v in VERDICTS)

    rows = []
    judged, excluded = split_records(records)
    for bug in judged:
        verdict = str(bug.get("verdict") or "UNKNOWN").upper()
        evidence = evidence_html(bug)
        link = _jira_url(jira_base, bug.get("key", ""))
        checked = esc(bug.get("reviewed_by") or "—")
        if bug.get("review_stale"):
            checked += ' <span class="stale">stale</span>'
        rows.append(
            "<tr>"
            f'<td><a href="{esc(link)}" rel="noreferrer">{esc(bug.get("key"))}</a></td>'
            f'<td>{esc(bug.get("component") or "—")}</td>'
            f'<td>{esc(bug.get("priority"))}</td>'
            f'<td>{esc(bug.get("team") or "—")}</td>'
            f'<td>{esc(bug.get("repo") or "—")}</td>'
            f"<td>{_badge(verdict)}</td>"
            f"<td>{evidence}</td>"
            f"<td>{checked}</td>"
            "</tr>"
        )

    not_testable_rows = "".join(
        "<tr>"
        f'<td><a href="{esc(_jira_url(jira_base, bug.get("key", "")))}" rel="noreferrer">'
        f'{esc(bug.get("key"))}</a></td>'
        f'<td>{esc(bug.get("priority"))}</td>'
        f'<td>{esc(bug.get("summary"))}</td>'
        f'<td>{esc(bug.get("rationale"))}</td>'
        f'<td>{esc(bug.get("suggestion") or "")}</td>'
        "</tr>"
        for bug in excluded
    )
    not_testable_section = (
        '<section id="not-testable" class="more">'
        f"<h2>Not testable after analysis ({len(excluded)})</h2>"
        "<p>Analysed and found to have no observable failure mode — build/CI work, image "
        "housekeeping, UX and feature tasks. Not evidence of coverage either way.</p>"
        "<table><thead><tr><th>Bug</th><th>Priority</th><th>Summary</th><th>Why not testable</th>"
        f"<th>Suggested fix</th></tr></thead><tbody>{not_testable_rows}</tbody></table></section>"
    ) if excluded else ""

    reviewed_note = ""
    if data.get("incomplete"):
        items = "".join(f"<li>{esc(i)}</li>" for i in data["incomplete"][:10])
        reviewed_note += (
            f'<div class="incomplete"><strong>INCOMPLETE — {len(data["incomplete"])} '
            "problem(s).</strong> Rendered with --allow-incomplete; do not read the "
            f"percentages as a measurement.<ul>{items}</ul></div>"
        )

    if stats["unchecked_claims"]:
        reviewed_note += (
            f'<p class="draft">Draft — {stats["unchecked_claims"]} of {stats["gaps"]} gap claims '
            "unchecked. A gap says the team has no test; a person confirms it before it is "
            "quoted.</p>"
        )
    elif stats["gaps"]:
        reviewed_note += f'<p class="draft">All {stats["gaps"]} gap claims checked by a reviewer.</p>'

    generated = data.get("generated_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    jql_html = (" · JQL <code>" + esc(data.get("jql")) + "</code>") if data.get("jql") else ""
    judged_pct = stats["covered_pct_of_decided"]
    judged_txt = "—" if judged_pct is None else f"{judged_pct}%"
    covered_n = stats["counts"]["COVERED"]
    decided_n = stats["decided"]
    groups = exclusion_groups(data)
    excluded_n = sum(g.get("count", 0) for g in groups)
    total_n = len(records) + excluded_n
    not_testable_n = stats["counts"]["NOT TESTABLE"]
    outside_html = (
        f" · {stats['outside_profile']} unknown because the code is in another component's repo"
    ) if stats["outside_profile"] else ""
    excluded_html = (
        '<p class="meta">Excluded: '
        + " · ".join(
            f"{g.get('count', 0)} {esc(g.get('reason') or 'no reason recorded')}" for g in groups
        )
        + "</p>"
    ) if groups else ""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Recurrence coverage — {esc(title)}</title>
<style>
:root{{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d1d9e0;--card:#f6f8fa;--link:#0969da}}
@media (prefers-color-scheme: dark){{
 :root{{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#3d444d;--card:#151b23;--link:#4493f8}}
}}
*{{box-sizing:border-box}}
body{{margin:0;padding:24px;background:var(--bg);color:var(--fg);
 font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}}
h1{{font-size:22px;margin:0 0 4px}}
.meta{{color:var(--muted);margin-bottom:16px}}
.cards{{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:8px;
 padding:10px 14px;min-width:96px}}
.card.linked{{text-decoration:none;color:inherit;cursor:pointer}}
.card.linked:hover{{border-color:var(--fg)}}
.card.linked::after{{content:" ↓";color:var(--muted);font-size:11px}}
.card .n{{font-size:20px;font-weight:600}}
.card .l{{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}}
table{{width:100%;border-collapse:collapse;margin-top:12px}}
th,td{{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase}}
a{{color:var(--link);text-decoration:none}}
a:hover{{text-decoration:underline}}
td a{{text-decoration:underline}}
.why{{margin-bottom:2px}}
code{{font:12px ui-monospace,SFMono-Regular,Menlo,monospace}}
.assert{{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);margin-top:4px}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;
 color:#fff;background:var(--badge)}}
.draft{{color:#9a6700;font-weight:600}}
.stale{{color:#b42318;font-size:11px;font-weight:600}}
.incomplete{{border:1px solid #b42318;background:rgba(180,35,24,.08);border-radius:8px;
 padding:10px 14px;margin:12px 0;color:#b42318}}
.incomplete ul{{margin:6px 0 0 18px;padding:0}}
</style></head><body>
<h1>Recurrence coverage — {esc(title)}</h1>
<div class="meta">Generated {esc(generated)}{jql_html}</div>
{reviewed_note}
<div class="cards">{cards}</div>
<p class="meta">{total_n} blockers · {len(records)} analysed ·
covered {covered_n} of {decided_n} with a verdict ({judged_txt}) ·
not testable {not_testable_n} · {stats['reviewed']} verdicts hand-checked{outside_html}</p>
{excluded_html}
<table><thead><tr><th>Bug</th><th>Component</th><th>Priority</th><th>Team</th><th>Repo</th><th>Verdict</th><th>Evidence</th><th>Checked</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
{not_testable_section}
</body></html>
"""
