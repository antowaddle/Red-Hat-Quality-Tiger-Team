# RHAI and RHOAIENG ticket conventions

What the tickets actually look like, and how the tracer reads them. Gathered from a sample of
blockers in both projects; re-check before trusting it a year from now.

## Two projects, split history

`RHAI` holds current work. `RHOAIENG` is the older project and carries most of the history:
hundreds of bugs per component back to 2023, and for some components the only closed blockers
that exist. Its tickets differ in two ways that matter here — they are much less likely to carry
a `### Source` block or a fix-PR link, and component names are not the same (`AI Hub` where RHAI
has `Model Registry`). So for RHOAIENG the component registry is the primary way to resolve a
repo, not the fallback, and UNKNOWN is the honest verdict when a ticket names nothing.

## The population is mostly auto-generated

A JQL of `project = RHAI AND priority = Blocker ORDER BY created DESC` returns, in order,
tickets like:

- `[model-serving] Failed tests (upgrade gcp) - 2 tests`
- `[ocpmcplo] Failed test: gateway-kuadrant/TestGatewayConformance/...` — one per failing test
- `[TEST ONLY][IGNORE — NO ACTION REQUIRED] ... Slack blocker alert delivery verification`
- `Conforma violation: test.no_failed_tests (validate-fbc) in ...`
- `aipcc-claudio quay.io/aipcc read credential is stale`
- `[3.6 GA Blocker] Dashboard: fix CVEs ...`

Hand-filed product defects are a minority. Only CVE/GHSA tickets are excluded automatically;
everything else — CHI grades, build failures, `[TEST ONLY]` alerts, stale images, downstream
syncs — is analysed and judged, because each may still name a behaviour nothing covers. A ticket
with no observable failure mode comes out NOT TESTABLE, per bug and visibly.

## Bot-filed tickets carry no failure mode

Most failing-suite tickets are opened by a bot — `devtestops jira bot` (TFA Sign-Off workflow)
or `rhoaieng automationbot` (e2e-failure-triage automation). The TFA ticket records only which
test failed, on which build and cluster, plus Component/Test/Class; there is no failure message,
no log link, and usually no comments. Closed tells you nothing about what happened.

The two are worth telling apart: the e2e-failure-triage tickets name the pull request, the Prow
run and the failing test, so they point at evidence; the TFA tickets do not. The report shows
both in the evidence column, and that is why a bot-filed ticket is normally UNKNOWN rather than
GAP — there is no failure mode in the record to test for.

## Issue type and status

Not every blocker is a Bug, and not every Bug is closed. Only `issuetype = Bug` in a closed
status is analysed; Tasks, Epics and open Bugs are excluded and counted separately.

## `### Source` block

Hand-filed and CI-filed defects often carry a description written from a template:

```
### Run context
- Build: rhoai-test-flow #31
### Source
- https://github.com/opendatahub-io/opendatahub-operator
- CI tests: https://github.com/opendatahub-io/opendatahub-tests
### Symptom
```

The repo URLs under `### Source` are the strongest signal available — better than a fix PR,
because they name the repo the run was testing even when nothing has been fixed yet. When two
repos appear, the one ending `-tests` is the shared test repo (`opendatahub-tests`); the other is
the code under test. The tracer records the code repo as `repo` and the rest as `guest_repos`, so
a hit in shared E2E is never mistaken for the component's own coverage.

## TFA test-failure block

Tickets created by the TFA Sign-Off workflow carry a labelled block:

```
**Component:** maas
**Test:** test_maas_inference_with_new_api_key_post_upgrade
**Class:** Maas Billing.TestMaaSInferenceWithLlmDPostUpgrade
```

The failing test is already known, so for these the useful question is the inverse one: did any
test in the component's own repo cover this behaviour, such that the failure could have been
caught before E2E?

Their triage labels are recorded but **do not exclude** the ticket — only CVEs are excluded.
Treat them as context for the judgement:

| Label | Meaning for the verdict |
|---|---|
| `tfa-product-bug` | real product issue found by a test — the strongest signal to look closely |
| `tfa-automation-bug`, `tfa-infra-issue`, `tfa-false-positive`, `tfa-duplicate` | likely nothing to assert, but say so per bug as NOT TESTABLE |
| `tfa-known-issue` | known before the run; note it in the rationale |
| `tfa-env-setup`, `tfa-wrong-assignment` | routing signal, not a coverage judgement |

## Components

`components` is populated on most issues and comes from a fixed roster — 103 values in RHAI at
the time of writing, including near-duplicates that must not be collapsed: `Model Serving`,
`Serving Orchestration`, and `Model as a Service` are three separate components.

Some issues carry two components; Jira lists the owning one first, and that is the one the bug is
grouped under. Some carry none at all — the credential, CVE, and Conforma tickets are the usual
suspects.

## Counting

`jira_search` through the Atlassian MCP returns `total: -1` on the `/search/jql` endpoint, so
the size of a population is not available from one call. Size it by paging, or from the REST
v2 endpoint that still returns a count. Do not present a count you inferred from one page.
