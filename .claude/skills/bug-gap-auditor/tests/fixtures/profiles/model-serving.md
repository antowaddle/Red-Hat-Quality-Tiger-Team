# Model Serving (test fixture)

Legacy per-team profile used by `tests/test_pipeline.py`. Not a real profile.

```json
{
  "team": "model-serving",
  "jira_components": ["Model Serving"],
  "area_labels": ["dashboard-area-model-serving"],
  "keywords": ["model controller", "model serving"],
  "unique_keywords": ["odh-model-controller", "isvc"],
  "repos": [
    {
      "name": "opendatahub-io/odh-model-controller",
      "role": "fix",
      "test_hint": "Ginkgo + envtest under test/ and pkg/",
      "guest_tests": ["opendatahub-io/opendatahub-tests"]
    }
  ],
  "last_verified": "2026-11-24",
  "notes": "Fixture only."
}
```
