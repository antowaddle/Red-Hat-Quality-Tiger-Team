# Run mechanics

Operational detail for historical-bug-coverage. SKILL.md states the rules; this file holds the exact
shapes, commands and templates. Load it when you are actually running or reviewing a run.

## bugs.json

One record per issue. `issuetype` and `status` drive classification and are required.

```json
{
  "key": "RHAI-12345",
  "reporter": "devtestops jira bot",
  "summary": "...",
  "issuetype": "Bug",
  "priority": "Blocker",
  "status": "Closed",
  "created": "2026-01-04",
  "components": ["Model Serving"],
  "labels": ["..."],
  "description": "plain text",
  "comments": ["plain text", "..."],
  "links": ["https://github.com/org/repo/pull/12"]
}
```

## records.json

`records.json` is the source of truth; the HTML and Markdown are views of it.

```json
{
  "schema": "historical-bug-coverage/1",
  "component": "AI Core Dashboard",
  "jql": "...",
  "repo_revision": "<sha>",
  "excluded": [
    {"reason": "CVE/GHSA image and dependency updates", "count": 1, "keys": ["RHAI-5366"]},
    {"reason": "open — not yet fixed, so recurrence does not apply", "count": 4, "keys": ["..."]}
  ],
  "bugs": [
    {
      "key": "RHAI-12345",
      "summary": "...",
      "priority": "Blocker",
      "component": "AI Core Dashboard",
      "team": "dashboard",
      "repo": "opendatahub-io/odh-dashboard",
      "revision": "<sha>",
      "verdict": "GAP",
      "filed_by": {"reporter": "devtestops jira bot", "origin": "TFA Sign-Off workflow"},
      "test_path": null,
      "test_line": null,
      "assertion": null,
      "rationale": "Why the verdict follows from the evidence.",
      "suggestion": "Suggested fix: the test to add (GAP), extend (PARTIAL) or keep (COVERED); the triage/build check otherwise.",
      "confidence": "high",
      "reason_code": null,
      "obsoleted_by": null,
      "reviewed_by": null
    }
  ]
}
```

`filed_by` is filled from `traced.json` at render time, so the judge does not have to copy
it. It puts "who opened this and which workflow produced it" in the evidence column — the
difference between a ticket someone investigated and one a bot filed with no failure mode.

`excluded` carries one entry per excluded population — CVE/GHSA, issue types other than Bug,
open bugs. They are reported as counts with reasons, never as verdicts.

## Cloning

```bash
set -eu
CACHE="$HOME/.cache/historical-bug-coverage/repos/$ORG/$REPO"
if [ -d "$CACHE/.git" ]; then
  git -C "$CACHE" fetch origin && git -C "$CACHE" reset -q --hard origin/main
else
  mkdir -p "$(dirname "$CACHE")"
  gh repo clone "$ORG/$REPO" "$CACHE" -- --depth 1
fi
git -C "$CACHE" rev-parse HEAD
```

Never clone into the working tree. If any command fails, mark that repo's bugs UNKNOWN and
record the reason.

## Fix PR files

```bash
python3 scripts/historical_bug_coverage/cli.py pr-files --bugs "$RUN/traced.json" --out "$RUN/traced.json" \
  --cache .bug-gap-auditor/cache/pr-files.json
```

Reads `files,state,mergedAt` for the first few PRs each bug links and writes `fix_files` and
`fix_prs` onto the bug. `fix_files` feeds the prefilter's sibling-test match, so a ticket with a
vague description still yields the file that broke. Bookkeeping paths (`CHANGELOG`, lockfiles,
`.github/`, `vendor/`) are dropped. Results are cached by PR URL.

A PR that cannot be read (no `gh` auth, network) sets `fix_pr_errors` and leaves the bug on
keyword matching. Say so in the report: those bugs have weaker shortlists, and "no plausible
test" is not the same as "no test".

## Resolution statuses

`resolved` (registry or evidence found it), `resolved_unprofiled` (census mode: repo known, no
registry entry), `component_only` (component known, no repo named), `ambiguous` (two entries or
two PRs disagree), `no_profile` (ticket names a repo nobody mapped), `unknown`.

Only `resolved` and `resolved_unprofiled` proceed to inventory.

## Report and delivery

```bash
python3 scripts/historical_bug_coverage/cli.py report --records "$RUN/records.json" --traced "$RUN/traced.json" \
  --out "$RUN/report.html" --md "$RUN/report.md"
```

Serve the run directory so the link opens in a browser:

```bash
cd "$RUN" && python3 -m http.server 8765 --bind 127.0.0.1 &
```

If 8765 is taken, pick another port and use it in both links. Say the server is running and how
to stop it: `lsof -ti:8765 | xargs kill`.

## The closing message

Report, Markdown, then a status line and a next step. Name the bugs — "the RBAC gap" means
nothing on its own; `RHAI-7692` does.

```markdown
Report: http://127.0.0.1:8765/report.html
Markdown: http://127.0.0.1:8765/report.md
Status: Draft — 1 gap claim still needs a person to check it.
Next: type `/historical-bug-coverage review`. It asks about RHAI-7692, which says there is no test
that the apiservers RBAC permission is granted.
```

Once every gap is checked:

```markdown
Status: all 1 gap claim checked by conor on 2026-11-25 — no draft left.
```

No gaps at all:

```markdown
Status: no gap claims — nothing to review.
```

Count gap claims only, list the keys in the order they will be asked, and never quote a
percentage — "1 gap unchecked" tells someone what to do, "50% covered" does not.

## Review

```bash
python3 scripts/historical_bug_coverage/cli.py review --records "$RUN/records.json" --next
python3 scripts/historical_bug_coverage/cli.py review --records "$RUN/records.json" --key RHAI-19600 --result correct --by conor
python3 scripts/historical_bug_coverage/cli.py review --records "$RUN/records.json" --key RHAI-21655 --result wrong \
    --verdict COVERED --note "asserted in merge_deployments_test.go" --by conor
python3 scripts/historical_bug_coverage/cli.py review --records "$RUN/records.json" --list
```

Answers are also written to `.bug-gap-auditor/reviews.json`, keyed by bug and repo.

**Do not run `--apply` unless the user asks for it.** A fresh run must show a fresh draft.

```bash
python3 scripts/historical_bug_coverage/cli.py review --records "$RUN/records.json" --apply
```

When asked for, it copies answers forward and marks any whose repository revision has changed as
`review_stale`, because a verdict is only true for the commit it was made against. Stale checks
do not count as checked. Say so in the status line:
`Status: Draft — 0 of 1 gap unchecked; 1 sign-off carried forward from a previous run.`

When asking a person to check, show them the key, the verdict, the file and line, and the quoted
assertion — they should be able to decide without opening the report.

## Failure handling

| Situation | Action |
|---|---|
| MCP unavailable | Stop; print setup instructions. Do not fall back to credential files. |
| Repo unresolved | UNKNOWN with reason; list candidate repos. |
| Clone/fetch fails | UNKNOWN for that repo's bugs; note it; continue. |
| No registry entry for the component | Run in census mode; group by the Jira component field. |
| Test file unreadable | UNKNOWN for that bug; do not downgrade to GAP. |
| Fix PR unreadable | Continue on keyword matching; note the weaker shortlist in the report. |
| Too many bugs | Judge the top N by priority then recency; keep every bug in the report. |
