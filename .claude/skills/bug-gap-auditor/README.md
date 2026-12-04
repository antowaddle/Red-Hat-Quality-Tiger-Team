# bug-gap-auditor

Standalone, component-first audit of historical Blocker bugs.

For every closed Blocker filed against a Jira component, answer one question: **if this came
back, would any existing test fail?** The output is a verdict with a quoted assertion, or a gap
report for visibility. It does not write tests — component teams own remediation.

This skill is independent of `quality-repo-analysis`. That skill scores a repository; this one
audits a Jira component's blocker history across whichever repositories those bugs live in.

## Quick start

```bash
/bug-gap-auditor --component "Model Serving"
/bug-gap-auditor RHAI-12345
/bug-gap-auditor --jql "project in (RHAI, RHOAIENG) AND priority = Blocker AND issuetype = Bug AND created >= 2025-01-01"
/bug-gap-auditor review
```

## Layout

| What | Where |
|---|---|
| Skill entry point | `SKILL.md` (this directory) |
| Engine (CLI, 9 stdlib-only modules) | this directory (`cli.py`, `trace_repo.py`, …) |
| Curated component registry | `components.json` |
| Procedure references | `references/` |
| Tests (73) | `tests/` |
| Run artefacts | `.bug-gap-auditor/runs/<timestamp>/` |

## Verdicts

`COVERED` · `PARTIAL` · `GAP` · `OBSOLETE` · `NOT TESTABLE` · `UNKNOWN`

- A COVERED/PARTIAL must quote the assertion that would fail, with path and line.
- No evidence means `UNKNOWN`, never `GAP`.
- The report refuses to render if any analysed bug is unjudged.

## Verify

```bash
python3 -m unittest discover -s .claude/skills/bug-gap-auditor/tests -v   # 73 OK
python3 .claude/skills/bug-gap-auditor/cli.py trace \
  --bugs .claude/skills/bug-gap-auditor/tests/fixtures/bugs.json --out /tmp/traced.json
```
