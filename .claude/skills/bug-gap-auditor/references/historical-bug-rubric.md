# Verdict rubric

## The question

Every verdict answers: **would an existing assertion fail if this bug recurred?**

Not "is there a test about this area". Not "does a test mention these words". The failure mode
from the bug is the subject; the assertion is the evidence.

## Verdict ladder

| Verdict | Test holds when | Evidence required |
|---|---|---|
| **COVERED** | A specific assertion fails when the bug's failure mode is reintroduced | Quoted assertion, file path, line |
| **PARTIAL** | A test exercises the same code path or entity but its assertions would still pass if the bug recurred | Quoted assertion plus a sentence on what it misses |
| **GAP** | No existing test asserts the behaviour the bug broke | The candidates considered and why each fails |
| **OBSOLETE** | The code path no longer exists — a later change removed or replaced it, so the failure cannot recur | `obsoleted_by`: the change, PR, or ticket that made it impossible |
| **NOT TESTABLE** | The bug is not a code behaviour: build pipeline, CI, docs, packaging, one-off migration | One line on the category |
| **UNKNOWN** | Cannot determine: repo unresolved, no profile, clone failed, test file unreadable, bug description too thin to identify the failure mode | The reason, verbatim |

When the ticket's code lives in another component's repo, say so and name that component:
*"belongs to Model as a Service (models-as-a-service) — not assessed here"*, with
`reason_code: repo_outside_profile`. Do not search this component's code and report the absence
as a GAP: it is a routing fact, not a coverage finding.

UNKNOWN is not a soft GAP. It means the tool could not see, and a human must look.

OBSOLETE is not a soft NOT TESTABLE. NOT TESTABLE means the bug was never code behaviour;
OBSOLETE means it was, and the code that could fail is gone. Say which change removed it —
"superseded" without a reference is an assertion, and assertions need evidence.

## Evidence rules

1. **Quote, don't summarise.** The assertion goes in verbatim. If you cannot quote a line,
   you do not have a COVERED verdict.
2. **Same failure mode, not same component.** A test that creates an `InferenceService` and
   asserts `status.ready` does not cover "creating one without RBAC returns Forbidden".
3. **A test that would fail for an unrelated reason is not coverage.**
4. **Assertions on the same object count.** If the bug was a wrong default and the test asserts
   the default, that is COVERED even if the test was written for something else.
5. **Absence of a test file is GAP, not UNKNOWN**, provided the repo was inventoried and the
   bug's failure mode is identifiable. UNKNOWN is for missing visibility, not missing tests.

## Confidence

| Level | When |
|---|---|
| high | Assertion quoted; failure mode unambiguous; test path is the obvious owner |
| medium | Assertion quoted, but the mapping relies on reading intent rather than a direct match |
| low | Failure mode itself is inferred from a terse bug report |

Low confidence with COVERED is the dangerous combination. Downgrade to PARTIAL, or mark the
rationale.

## Calibration

The first report will look bad — the historical distribution in sibling tooling runs around
10–15% covered, 10–15% partial, 70–75% gap. That is the baseline, not evidence the rubric is
wrong.

Tune in this order:

1. Hand-check at least one verdict of each class, through `review`, so `reviewed_by` is set.
2. Count false COVEREDs separately from false GAPs. A false COVERED is the dangerous one.
3. If false GAPs dominate, the prefilter is too narrow — raise `--top` before touching the
   rubric.
4. If false COVEREDs dominate, the evidence rule was applied loosely. Re-read rule 2.

Do not publish a coverage percentage for a team until at least one verdict of each class has
been hand-checked. A number nobody has verified is worse than no number.
