"""Command line entry point for historical-bug coverage.

    cli.py trace      --bugs bugs.json --profiles profiles/ --out traced.json [--repo org/repo]
    cli.py inventory  --repo /path/to/clone --name org/repo --out tests.json
    cli.py prefilter  --bugs traced.json --tests tests-*.json --top 5 --out candidates.json
    cli.py report     --records records.json --traced traced.json --out report.html [--md report.md]
    cli.py check      --traced traced.json --records records.json
    cli.py review     --records records.json [--next | --list | --apply | --key K --result ...]

Python 3.9+, standard library only.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import inventory as inventory_mod  # noqa: E402
import pr_files as pr_files_mod  # noqa: E402
import prefilter as prefilter_mod  # noqa: E402
import profiles as profiles_mod  # noqa: E402
import report as report_mod  # noqa: E402
import trace_repo  # noqa: E402
import validate as validate_mod  # noqa: E402

DEFAULT_CACHE = ".bug-gap-auditor/cache/inventory"
_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"wrote {path}")


def cmd_trace(args):
    bugs = _read(args.bugs)
    if isinstance(bugs, dict):
        bugs = bugs.get("bugs", [])
    profiles = profiles_mod.load_profiles(args.profiles)
    traced = trace_repo.trace_all(bugs, profiles, override=args.repo)
    resolved = sum(
        1 for b in traced if b["trace"]["status"] in ("resolved", "resolved_unprofiled")
    )
    mode = "census (no registry)" if not profiles else f"registry: {len(profiles)} entries"
    _write(args.out, {"mode": mode, "bugs": traced})
    print(f"traced {len(traced)} bugs, {resolved} with a repo, {len(traced) - resolved} without — {mode}")

    kinds, components = {}, {}
    for bug in traced:
        kind = bug["trace"].get("kind", "unknown")
        kinds[kind] = kinds.get(kind, 0) + 1
        name = bug["trace"].get("component") or "(no component)"
        components[name] = components.get(name, 0) + 1
    print("kinds: " + ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
    print("components:")
    for name, count in sorted(components.items(), key=lambda x: -x[1]):
        print(f"  {count:3d}  {name}")

    blind = [b for b in traced
             if not (b.get("comments") or b.get("links") or b.get("description"))]
    if blind and len(blind) == len(traced):
        print("WARNING: no bug carries a description, comment or link. Collection dropped the "
              "fields, so there is nothing to trace and no fix PR to read — re-collect with "
              "descriptions, comments and issue links before judging.")
    elif blind:
        print(f"WARNING: {len(blind)} bug(s) have no description, comment or link: "
              + ", ".join(b.get("key", "?") for b in blind[:10]))

    unresolved = [b for b in traced if b["trace"]["status"] not in ("resolved", "resolved_unprofiled")]
    if unresolved:
        print("without a repo:")
        for bug in unresolved:
            print(f"  {bug.get('key')}: {bug['trace']['status']} — {bug['trace']['reason']}")
    return 0


def cmd_pr_files(args):
    data = _read(args.bugs)
    bugs = data.get("bugs", data if isinstance(data, list) else [])
    bugs, summary = pr_files_mod.enrich(
        bugs, cache_path=args.cache, max_prs=args.max_prs, max_files=args.max_files,
    )
    out = dict(data, bugs=bugs) if isinstance(data, dict) else {"bugs": bugs}
    _write(args.out, out)
    print(
        f"{summary['bugs_with_pr']} bugs link a PR; {summary['prs_read']} read, "
        f"{summary['prs_failed']} failed, {summary['cached']} cached — "
        f"{summary['bugs_with_files']} now have fix-file paths"
    )
    if summary["prs_failed"]:
        print("some PRs could not be read (gh auth or network); those bugs keep keyword-only "
              "shortlists — say so in the report rather than treating them as GAPs")
    return 0


def cmd_inventory(args):
    repo_path = Path(args.repo)
    name = args.name or repo_path.name
    ok, message = inventory_mod.refresh_repo(repo_path, not args.no_refresh)
    if message == "refreshed":
        print(f"refreshed {name} to its upstream")
    elif not ok:
        print(f"WARNING: could not refresh {name}: {message}; using current checkout",
              file=sys.stderr)
    data = inventory_mod.inventory_cached(repo_path, name, args.cache)
    _write(args.out, data)
    print(
        f"{name} @ {data['revision'][:12]}: {data['test_file_count']} test files, "
        f"{data['test_count']} tests" + (" (cached)" if data.get("from_cache") else "")
    )
    return 0


def cmd_prefilter(args):
    data = _read(args.bugs)
    bugs = data.get("bugs", data if isinstance(data, list) else [])
    inventories = [_read(path) for path in args.tests]
    out = prefilter_mod.prefilter_all(bugs, inventories, top=args.top)
    _write(args.out, {"bugs": out})
    empty = sum(1 for b in out if not b.get("candidates"))
    print(f"{len(out)} bugs, {empty} with no candidates (read: no plausible test)")
    return 0


def cmd_report(args):
    data = report_mod.load_records(args.records)
    data.setdefault("generated_at", None)

    if args.traced:
        traced = _read(args.traced)
        bugs = traced.get("bugs", traced if isinstance(traced, list) else [])
        # Who filed each ticket belongs to the report, not to the judge's memory.
        by_key = {b.get("key"): (b.get("trace") or {}).get("filed_by") for b in bugs}
        for record in data["bugs"]:
            if not record.get("filed_by") and by_key.get(record.get("key")):
                record["filed_by"] = by_key[record["key"]]
        issues = validate_mod.validate(bugs, data["bugs"])
        if issues:
            print(f"INCOMPLETE: {len(issues)} problem(s) found; no report written.")
            for issue in issues:
                print(f"  {issue}")
            if not args.allow_incomplete:
                print(
                    "\nJudge every analysed bug, or re-run with --allow-incomplete to render a "
                    "report stamped as incomplete."
                )
                return 2
            data["incomplete"] = issues
            print("Continuing because --allow-incomplete was passed; the report will say so.")

    html = report_mod.render_html(data, jira_base=args.jira_base)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(html, encoding="utf-8")
    print(f"wrote {args.out}")
    if args.md:
        md = report_mod.render_markdown(data, jira_base=args.jira_base)
        Path(args.md).write_text(md, encoding="utf-8")
        print(f"wrote {args.md}")
    stats = report_mod.rollup(data["bugs"])
    print(
        f"{stats['total']} bugs — "
        + ", ".join(f"{k}: {v}" for k, v in stats["counts"].items() if v)
    )
    if stats["unchecked_claims"]:
        print(f"note: {stats['unchecked_claims']} gap claim(s) unchecked; the report is draft")
    return 0


def _card_header(lines, verdict, bug):
    summary = (bug.get("summary") or "").replace("|", "/")
    lines.append(f"### {verdict} `{bug.get('key')}` — {summary}")
    lines.append("")
    rationale = (bug.get("rationale") or "").strip()
    if rationale:
        lines.append(rationale)
        lines.append("")
    detector = bug.get("detector")
    if detector:
        lines.append(f"**Detected by:** {detector}")
        lines.append("")


def _card_fix(lines, bug):
    fix = (bug.get("suggestion") or "").replace("|", "/")
    url = report_mod.fix_url(bug)
    if url:
        fix += f" — {report_mod.fix_prefix(bug)}[`{report_mod.fix_label(bug)}`]({url})"
    if fix:
        lines.append(f"**Suggested fix:** {fix}")
        lines.append("")


def cmd_summary(args):
    """Write a compact Markdown section for a host report (e.g. quality-repo-analysis).

    The host report stays about a repository; this section states the component the coverage
    belongs to and the repos that component includes, so the two units are never conflated.
    """
    data = report_mod.load_records(args.records)
    bugs = data.get("bugs") or []
    counts, reasons = {}, {}
    for bug in bugs:
        verdict = bug.get("verdict") or "UNKNOWN"
        counts[verdict] = counts.get(verdict, 0) + 1
        if verdict == "UNKNOWN":
            code = bug.get("reason_code") or "unspecified"
            reasons[code] = reasons.get(code, 0) + 1
    covered = counts.get("COVERED", 0)
    decided = covered + counts.get("PARTIAL", 0) + counts.get("GAP", 0)
    gaps = sorted((b for b in bugs if b.get("verdict") == "GAP"), key=lambda b: b.get("key", ""))
    component = args.component or data.get("component") or "(unknown component)"

    lines = [f"## Historical Bug Coverage — {component}", ""]
    if args.repos:
        lines += ["Coverage is for the component, which includes: "
                  + ", ".join(f"`{r}`" for r in args.repos) + ".", ""]
    if not bugs:
        lines += ["**Not assessed** — no bugs were collected for this component.", ""]
    else:
        lines += ["| Verdict | Count |", "|---|---|"]
        for verdict in ("COVERED", "PARTIAL", "GAP", "NOT TESTABLE", "UNKNOWN"):
            if counts.get(verdict):
                lines.append(f"| {verdict} | {counts[verdict]} |")
        lines.append("")
        if decided:
            pct = 100.0 * covered / decided
            lines.append(
                f"**Decided:** {covered} covered, {counts.get('PARTIAL', 0)} partial, "
                f"{counts.get('GAP', 0)} gap of {decided} ({pct:.0f}% covered). "
                "NOT TESTABLE and UNKNOWN are excluded from the denominator.")
        else:
            lines.append("**Decided:** none — no bug could be judged.")
        lines.append("")
        if reasons:
            lines.append("**UNKNOWN reasons:** "
                         + ", ".join(f"{k} ({v})" for k, v in sorted(reasons.items())))
            lines.append("")
        if gaps:
            lines.append("**Gaps**")
            lines.append("")
            for bug in gaps:
                _card_header(lines, "GAP", bug)
                searched = bug.get("code_searched")
                if searched:
                    url = report_mod.source_url(bug.get("repo"), bug.get("revision"), searched)
                    if url:
                        lines.append(f"**Code searched:** [`{searched.split('/')[-1]}`]({url})")
                        lines.append("")
                _card_fix(lines, bug)

        partials = [b for b in bugs if b.get("verdict") == "PARTIAL"]
        if partials:
            lines.append("**Partial — related coverage exists, but the regression could slip through**")
            lines.append("")
            for bug in partials:
                _card_header(lines, "PARTIAL", bug)
                test_path = bug.get("test_path")
                if test_path:
                    url = report_mod.source_url(
                        bug.get("repo"), bug.get("revision"), test_path, bug.get("test_line"))
                    label = test_path.split("/")[-1]
                    if bug.get("test_line"):
                        label += f":{bug['test_line']}"
                    lines.append(f"**Existing test:** [{label}]({url})" if url
                                 else f"**Existing test:** {label}")
                    lines.append("")
                    assertion = (bug.get("assertion") or "").strip().replace("\n", " ")
                    if assertion:
                        lines.append(f"**What it asserts:** {assertion}")
                        lines.append("")
                _card_fix(lines, bug)
    text = "\n".join(lines)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


def cmd_check(args):
    traced = _read(args.traced)
    bugs = traced.get("bugs", traced if isinstance(traced, list) else [])
    data = report_mod.load_records(args.records)
    issues = validate_mod.validate(bugs, data["bugs"])
    if not issues:
        print(f"complete: {len(data['bugs'])} records, every analysed bug judged")
        return 0
    print(f"INCOMPLETE: {len(issues)} problem(s)")
    for issue in issues:
        print(f"  {issue}")
    return 1


def _overlay_key(record):
    return f"{record.get('key')}|{record.get('repo') or '-'}"


def _load_overlay(path):
    path = Path(path)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_overlay(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _unchecked(records):
    """Gap claims a person has not signed off, weakest confidence first.

    Only GAPs are queued. A GAP says 'your team has no test for this' — the claim that gets
    acted on, and the one that costs credibility when it is wrong. COVERED verdicts are not
    put in front of a reviewer.
    """
    pending = [
        r for r in records
        if str(r.get("verdict", "")).upper() == "GAP"
        and (not r.get("reviewed_by") or r.get("review_stale"))
    ]
    return sorted(
        pending,
        key=lambda r: (_CONFIDENCE_ORDER.get(str(r.get("confidence", "high")), 3), r.get("key", "")),
    )


def cmd_review(args):
    path = Path(args.records)
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("bugs", data if isinstance(data, list) else [])

    if args.apply:
        overlay = _load_overlay(args.overlay)
        applied = stale = 0
        for record in records:
            entry = overlay.get(_overlay_key(record))
            if not entry:
                continue
            record["verdict"] = entry["verdict"]
            record["reviewed_by"] = entry["reviewed_by"]
            record["reviewed_at"] = entry["reviewed_at"]
            record["review_note"] = entry.get("note", "")
            if entry.get("verdict_before"):
                record["verdict_before"] = entry["verdict_before"]
            if entry.get("revision") and entry["revision"] != record.get("revision"):
                record["review_stale"] = True
                stale += 1
            else:
                record.pop("review_stale", None)
                applied += 1
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"applied {applied} review(s); {stale} marked stale (repo moved since review)")
        return 0

    if args.list:
        pending = _unchecked(records)
        if not pending:
            print("nothing left to check")
            return 0
        for record in pending:
            mark = " (stale)" if record.get("review_stale") else ""
            print(f"  {record['key']:<14} {record.get('verdict', '?'):<12}{mark}")
        print(f"\n{len(pending)} unchecked")
        return 0

    if args.next:
        pending = _unchecked(records)
        if not pending:
            print("nothing left to check")
            return 0
        record = pending[0]
        print(f"\n{record['key']} — {record.get('verdict')}")
        print(f"  {record.get('summary', '')}")
        print(f"  why: {record.get('rationale', '')}")
        if record.get("test_path"):
            loc = record["test_path"]
            if record.get("test_line"):
                loc += f":{record['test_line']}"
            print(f"  file: {loc}")
        if record.get("assertion"):
            print(f"  assertion: {record['assertion']}")
        print(f"\n  {len(pending)} unchecked. Record with:")
        print(f"  cli.py review --records {args.records} --key {record['key']} --result correct")
        return 0

    if not args.key or not args.result:
        print("give --next, --list, --apply, or --key with --result")
        return 2

    record = next((r for r in records if r.get("key") == args.key), None)
    if record is None:
        print(f"{args.key} is not in {args.records}")
        return 2

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    before = record.get("verdict")
    if args.result == "wrong" and args.verdict:
        record["verdict_before"] = before
        record["verdict"] = args.verdict.upper()
    record["reviewed_by"] = args.by
    record["reviewed_at"] = stamp
    record["review_note"] = args.note
    record.pop("review_stale", None)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    overlay = _load_overlay(args.overlay)
    overlay[_overlay_key(record)] = {
        "verdict": record["verdict"],
        "verdict_before": record.get("verdict_before"),
        "reviewed_by": args.by,
        "reviewed_at": stamp,
        "note": args.note,
        "revision": record.get("revision"),
    }
    _save_overlay(args.overlay, overlay)

    if record.get("verdict") != before:
        print(f"{args.key}: {before} -> {record['verdict']} (checked by {args.by})")
    else:
        print(f"{args.key}: {record['verdict']} confirmed by {args.by}")
    print(f"{len(_unchecked(records))} unchecked")
    return 0


def cmd_components(args):
    """List the components whose code lives in a repo.

    Repo-first callers (quality-repo-analysis scores one repository) need the inverse of the
    registry: given org/repo, which Jira component's bugs should be audited? Entries with no
    repos are skipped by the loader, so they never produce a false match.
    """
    profiles = profiles_mod.load_profiles(args.profiles)
    wanted = (args.repo or "").strip().lower()
    matched = []
    for profile in profiles:
        names = [r["name"].lower() for r in profile["repos"]]
        if wanted in names:
            matched.append({
                "component": (profile.get("jira_components") or [None])[0],
                "team": profile.get("team"),
                "repos": [r["name"] for r in profile["repos"]],
            })
    print(json.dumps({"repo": args.repo, "components": matched}, indent=2))
    if not matched:
        print(f"no component maps to {args.repo}", file=sys.stderr)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="historical-bug-coverage")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("trace", help="resolve bugs to repos and components")
    p.add_argument("--bugs", required=True)
    p.add_argument("--profiles", default=str(HERE / "components.json"))
    p.add_argument("--repo", default=None, help="force a repo and skip tracing")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("components", help="list components whose code lives in a repo")
    p.add_argument("--repo", required=True, help="org/repo")
    p.add_argument("--profiles", default=str(HERE / "components.json"))
    p.set_defaults(func=cmd_components)

    p = sub.add_parser("pr-files", help="read the files each fix PR changed")
    p.add_argument("--bugs", required=True, help="traced.json; rewritten in place with fix_files")
    p.add_argument("--out", required=True)
    p.add_argument("--cache", default=".bug-gap-auditor/cache/pr-files.json")
    p.add_argument("--max-prs", type=int, default=3,
                   help="PRs read per bug; the fix is usually the first one linked")
    p.add_argument("--max-files", type=int, default=100)
    p.set_defaults(func=cmd_pr_files)

    p = sub.add_parser("inventory", help="inventory the tests in a cloned repo")
    p.add_argument("--repo", required=True)
    p.add_argument("--name", default=None, help="org/repo, defaults to the directory name")
    p.add_argument("--cache", default=DEFAULT_CACHE)
    p.add_argument("--no-refresh", action="store_true",
                   help="skip fetching the clone to its upstream (faster, may use stale code)")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_inventory)

    p = sub.add_parser("prefilter", help="rank candidate tests per bug")
    p.add_argument("--bugs", required=True, help="traced.json")
    p.add_argument("--tests", required=True, nargs="+", help="one or more inventory files")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_prefilter)

    p = sub.add_parser("report", help="render HTML/Markdown from verdict records")
    p.add_argument("--records", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--md", default=None)
    p.add_argument("--traced", default=None,
                   help="traced.json; when given, the run is checked for completeness first")
    p.add_argument("--allow-incomplete", action="store_true",
                   help="render anyway, stamped as incomplete")
    p.add_argument("--jira-base", default=report_mod.DEFAULT_JIRA)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("summary", help="render a compact Markdown section for a host report")
    p.add_argument("--records", required=True)
    p.add_argument("--component", default=None)
    p.add_argument("--repos", nargs="*", default=[])
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("check", help="verify every analysed bug has a real verdict")
    p.add_argument("--traced", required=True)
    p.add_argument("--records", required=True)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("review", help="check verdicts: gaps only, signed by a person")
    p.add_argument("--records", required=True)
    p.add_argument("--overlay", default=".bug-gap-auditor/reviews.json",
                   help="where signed-off verdicts are remembered across runs")
    p.add_argument("--next", action="store_true", help="show the next verdict to check")
    p.add_argument("--list", action="store_true", help="list everything still unchecked")
    p.add_argument("--apply", action="store_true",
                   help="copy saved reviews onto this run's records, flagging stale ones")
    p.add_argument("--key", default=None)
    p.add_argument("--result", choices=["correct", "wrong"], default=None)
    p.add_argument("--verdict", default=None, help="replacement verdict when --result wrong")
    p.add_argument("--note", default="")
    p.add_argument("--by", default=os.environ.get("USER", "reviewer"))
    p.set_defaults(func=cmd_review)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
