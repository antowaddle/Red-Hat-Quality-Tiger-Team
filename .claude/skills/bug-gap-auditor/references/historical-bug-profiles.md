# Component registry

One file: `references/historical_bug_components.json`. It maps a Jira component to the repository where that
component's code lives, so a bug can be traced when the ticket names no repo.

It is one file on purpose. What must not be shared is the `repos` list — two components in
different repos cannot share one — so each entry carries its own.

## Entry

```json
{
  "component": "AI Core Dashboard",
  "team": "dashboard",
  "repos": ["opendatahub-io/odh-dashboard"],
  "last_verified": "2026-11-25",
  "confidence": "confirmed",
  "notes": "Repo named in every ticket that carries file paths."
}
```

| Field | Required | Meaning |
|---|---|---|
| `component` | yes | The exact string in the issue's `components` field. Check it — `Model Serving`, `Serving Orchestration` and `Model as a Service` are different components. |
| `repos` | yes to be used | `org/repo`, first entry is the primary. An entry with `[]` is skipped: declaring a component without a repo is safer than guessing one. |
| `team` | no | Display label; defaults to the component name. |
| `last_verified` | no | `YYYY-MM-DD`, set when someone checked the mapping against real tickets. |
| `confidence` | no | `confirmed` (a ticket or build metadata named the repo), `likely`, `unverified`. Read by humans, not code. |
| `notes` | no | Why the entry says what it says, including which tickets are evidence. |
| `area_labels` | no | `dashboard-area-*` labels, for the components that still carry them. |
| `keywords` / `unique_keywords` | no | Last-resort text matching. Weak; prefer the component field. |

## How a bug is resolved

1. The description's `### Source` block, then a fix-PR URL in comments or links.
2. Otherwise the ticket's `components`, in Jira's order, against this registry.
3. Still nothing → `component_only`, reported as such.

The registry is a fallback: it never overrides a repo the ticket names itself — evidence beats
configuration.

## Adding a component

Copy an existing entry, put the exact Jira component string in `component`, and the repo in
`repos`. If you don't know the repo, add the entry with `"repos": []` and `"confidence":
"unknown"` — it documents the gap without behaving wrongly, because empty entries are skipped.

To find the repo: open a few closed bugs and look for a `### Source` block or a fix-PR link, or
check the repository's `.tekton` for the Konflux component name the tickets carry. Do not infer
it from the component's name; that is how `RHAI-22252` was searched in the wrong repository.

## Legacy

`load_profile` still reads the old per-team Markdown format (`profiles/<team>.md` with one
fenced JSON block) and converts it to entries. New work goes in `components.json`.
