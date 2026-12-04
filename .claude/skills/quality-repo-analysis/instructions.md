# Quality Repository Analysis - Instructions

## Task

Analyze a given repository's quality practices and provide actionable recommendations.

## Input

- Repository URL (required)
- Branch name (optional, defaults to main/master)

## Out of Scope — DO NOT Report

The following tools are handled by org-level or downstream pipeline tooling
and are **not part of this analysis**. Even if you discover them in the repo,
do NOT mention them in the scorecard, findings, recommendations, quick wins,
comparison tables, file references, or any other part of the report:

- Container vulnerability scanners: Trivy, Snyk, Grype, ACS
- SAST tools: CodeQL, gosec (standalone), Semgrep
- Secret detection: gitleaks, TruffleHog, detect-secrets
- Supply chain: SBOM generation, image signing, image attestation, Sigstore, cosign
- Dependency scanning (separate from Dependabot/Renovate config checks)

If the repo has these configured, that is fine — they are simply not scored
or reported by this skill. Mentioning them creates confusion about what teams
should act on.

## How to Execute

**DO NOT use the Agent tool for this analysis.**

Instead, perform the analysis yourself in the main conversation:
1. Use git:shallow-clone skill or Bash tool to clone the repository
2. Analyze all aspects described in the Process steps below
3. Use the Write tool to save the markdown report as `quality-analysis-{repo-name}.md`
4. Use Bash tool to run the HTML generator

This ensures the files are written to the correct location and permissions are properly handled.

## Process

### Step 0: Pre-flight Checks

**CRITICAL**: Verify Python dependencies before starting the analysis.

1. **Check PyYAML availability**
   - Run this command to verify PyYAML can be imported:
   ```bash
   uv run --with pyyaml python3 -c "import yaml; print('✅ PyYAML available')"
   ```

2. **If the check fails**, install dependencies:
   ```bash
   uv pip install -r .claude/skills/quality-repo-analysis/requirements.txt
   ```
   Or use `uv run --with pyyaml` to automatically handle dependencies.

3. **Do NOT proceed** with the analysis until PyYAML is confirmed available.
   - Without PyYAML, the HTML generator will fall back to a less reliable parser
   - This can result in missing data in the final report

### Step 1: Repository Discovery

1. Clone or access the repository
2. Identify repository type (operator, web app, CLI, library)
3. Detect primary language(s) (Go, TypeScript, Python, Java, etc.)
4. Identify framework (Kubernetes operator, React app, etc.)

### Step 2: CI/CD Analysis

Analyze `.github/workflows/` or equivalent CI configuration:

1. **Workflow Inventory**
   - List all workflows and their triggers
   - Identify PR-triggered vs. periodic workflows
   - Check for concurrency control
   - Verify caching strategies

2. **Test Automation**
   - What tests run on PRs?
   - What tests are manual/dispatch-only?
   - Are E2E tests automated or manual?
   - Test execution time and parallelization

3. **Build Process**
   - Image build configuration
   - Multi-architecture support
   - Build caching and optimization

**What We Check (CI/CD Automation dimension, 15% weight):**
- Files: `.github/workflows/*.yml`, `.github/workflows/*.yaml`, `.gitlab-ci.yml`, `Jenkinsfile`, `Taskfile.yml`
- Patterns: `Makefile` test/build targets, `on: pull_request`, `on: schedule`
- CI grep: `concurrency:`, `cache:`, `strategy:` (matrix), `runs-on:`, `timeout-minutes:`
- Parallelization: `parallel:`, `shard`, `split`, matrix strategy entries

### Step 3: Test Coverage Analysis

Examine test files and configuration:

1. **Unit Tests**
   - Count test files (e.g., `*_test.go`, `*.spec.ts`)
   - Identify testing framework
   - Calculate test-to-code ratio
   - Check coverage generation

2. **Integration Tests**
   - Identify integration test suites
   - Check for test isolation
   - Review test data management
   - Assess test fixtures

3. **E2E Tests**
   - Examine E2E test infrastructure
   - Check multi-version testing
   - Review test scenarios coverage
   - Validate cluster setup (Kind, Minikube, etc.)

4. **Coverage Tracking**
   - Check for coverage file generation
   - Verify codecov/coveralls integration
   - Look for coverage thresholds
   - Check PR coverage reporting

**What We Check (this step feeds three dimensions):**

*Unit Tests (15% weight):*
- Files: `*_test.go`, `*.spec.ts`, `*.test.ts`, `*_test.py`, `*.spec.js`, `*.test.js`
- Config: `pytest.ini`, `vitest.config.*`, `jest.config.*`, `go.mod` (test dependencies)
- Patterns: test-to-code file ratio, testing framework detection, test isolation (`t.Parallel()`, `beforeEach`)

*Integration/E2E (20% weight):*
- Directories: `e2e/`, `integration/`, `test/e2e/`, `tests/integration/`, `test/integration/`
- Cluster setup: `Kind`, `Minikube`, `envtest`, `setup-envtest`
- Multi-version: matrix strategies testing multiple K8s/OCP versions
- Patterns: `testcontainers`, `docker-compose` in test context, `ginkgo`, `cypress`, `playwright`

*Coverage Tracking (10% weight):*
- Files: `.codecov.yml`, `codecov.yml`, `.coveragerc`, `coveralls.yml`
- CI grep: `--coverprofile`, `pytest-cov`, `--coverage`, `coverageThreshold`, `coverage-minimum`
- PR reporting: `codecov/codecov-action`, coverage comment bots, threshold enforcement

### Step 3c: Historical Bug Coverage (additional, not scored)

Run this after Step 3 unless `--skip-history` was passed. It uses the standalone
`bug-gap-auditor` engine — do not reimplement it. Requires Jira (Atlassian MCP) and `gh`. If
either is unavailable, append the section as "not assessed" and continue; never fail the run.

**Scope the population to Cypress-detected blockers** by adding this to the JQL:
`AND labels = cypress_found_bug`. These are **backend bugs caught by the frontend Cypress test
suite**; put the sentence "**Note: The following are backend bugs caught by the frontend Cypress
test suite** — detected in Cypress E2E runs and labelled `cypress_found_bug`." directly under
the section heading. This section is rendered **inside this quality report** — do not create or
link a separate bug report; the quality report is the deliverable.

1. **Resolve the component that owns this repository:**
   ```bash
   python3 .claude/skills/bug-gap-auditor/cli.py components --repo owner/repo
   ```
   - **No match** → note "Historical Bug Coverage — not assessed (no component maps to this
     repo)" and continue.
   - **One or more matches** → audit each component using Steps 2–6 of
     `.claude/skills/bug-gap-auditor/SKILL.md` (collect closed Blocker bugs with the Cypress
     label, trace, inventory, prefilter, judge, render). Write artefacts under
     `.bug-gap-auditor/runs/<timestamp>/`.

2. **Summarise each component** into a Markdown section:
   ```bash
   python3 .claude/skills/bug-gap-auditor/cli.py summary \
     --records <run>/records.json --component "<name>" \
     --repos <repos...> --out <run>/coverage-summary.md
   ```

3. **Insert the section(s)** immediately after the **Critical Gaps** section and before **Quick
   Wins**. **Do not** add them to the YAML scorecard and **do not** change `overall_score`.
   Coverage is per-component; the section names the repos it covers.

### Step 4: Static Analysis Assessment

Review linting, FIPS compliance, and dependency management:

1. **Linting Configuration**
   - Go: `.golangci.yaml`, number of enabled linters
   - TypeScript: `eslintrc`, `tsconfig.json` strictness
   - Python: `ruff.toml`, `flake8`, `mypy.ini`

2. **Pre-commit Hooks**
   - Check `.pre-commit-config.yaml`
   - Verify hook enforcement
   - Review configured checks

3. **FIPS Compatibility**

   Scan for non-FIPS-compliant cryptographic usage and verify FIPS build configuration:

   *Source Code Patterns:*
   - **Go**: grep for `crypto/md5`, `crypto/des`, `crypto/rc4`, `math/rand` (non-crypto rand used in security context); check for FIPS build tags (`//go:build fips`, `//go:build boringcrypto`)
   - **Python**: grep for `hashlib.md5`, `Crypto.Cipher.Blowfish`, `Crypto.Cipher.DES`, `Crypto.Cipher.ARC4`
   - **General**: hardcoded crypto keys/IVs (hex strings > 16 chars assigned to key-like variables), custom PRNG implementations

   *Build Configuration:*
   - **Go build**: `-tags=fips` or `-tags=strictfipsruntime` in Makefile/CI; `GOEXPERIMENT=boringcrypto`; `CGO_ENABLED=1` with boringssl
   - **Dockerfile base images**: UBI-based images (FIPS-capable) vs alpine/debian (not FIPS-capable without extra work). Look for `FROM registry.access.redhat.com/ubi` vs `FROM alpine` or `FROM debian`
   - **OpenSSL**: FIPS provider config (`openssl.cnf` with `fips = fips_sect`), BoringCrypto linkage in Go binaries

4. **Dependency Alerts**
   - Dependabot configuration (`.github/dependabot.yml`) — check it exists and covers relevant ecosystems (gomod, pip, npm, docker)
   - Renovate configuration (`renovate.json`, `.renovaterc`, `.renovaterc.json`) — check it exists
   - This is a binary check: present or absent. No quality judgment on config depth beyond ecosystem coverage
   - Auto-merge policies for patch/minor updates

**What We Check (Static Analysis dimension, 10% weight):**
- Files: `.golangci.yaml`, `.golangci.yml`, `.eslintrc.*`, `eslint.config.*`, `ruff.toml`, `.flake8`, `mypy.ini`, `.pre-commit-config.yaml`
- Patterns: `.github/dependabot.yml`, `renovate.json`, `.renovaterc`, `.renovaterc.json`
- Source grep: `crypto/md5`, `crypto/des`, `crypto/rc4`, `math/rand`, `hashlib.md5`, `Crypto.Cipher.Blowfish`, `Crypto.Cipher.DES`, `Crypto.Cipher.ARC4`
- Build grep: `-tags=fips`, `-tags=strictfipsruntime`, `GOEXPERIMENT=boringcrypto`, `CGO_ENABLED=1`
- Dockerfile grep: `FROM registry.access.redhat.com/ubi`, `FROM alpine`, `FROM debian`

### Step 5: Build Integration Analysis (CRITICAL)

**NEW - CRITICAL DIMENSION**: Analyze PR-time build validation

1. **PR Build Validation**
   - Does PR workflow build Docker image?
   - Build mode testing (RHOAI vs ODH, etc.)
   - Multi-stage build validation
   - Image startup testing

2. **Integration Testing**
   - Operator manifest application
   - Kustomize overlay validation
   - Kind/Minikube deployment testing
   - Module Federation validation (if applicable)

3. **Manifest Generation**
   - ConfigMap generation validation
   - Kustomize build verification
   - CRD installation testing (operators)
   - Resource manifest validation

4. **Cross-Component Build** (Monorepos)
   - All packages build together
   - Module Federation remotes validated
   - BFF services buildable
   - Integration manifests correct

**Critical Gap**: If PR builds pass but Konflux/production builds fail:
- No PR-time Konflux simulation
- No operator integration testing
- Build issues discovered post-merge

**What We Check (Build Integration dimension, 15% weight):**
- Files: `.github/workflows/*.yml` (PR-triggered), `Makefile`, `Dockerfile`, `Containerfile`
- Patterns: `kustomize build`, `kubectl apply --dry-run`, `kind create cluster`, `minikube start`
- CI grep: `docker build`, `podman build`, `make build`, `go build`, `make docker-build`
- Operator patterns: `make bundle`, `make deploy`, `envtest`, CRD install steps
- Monorepo: cross-package build validation, module federation checks

### Step 6: Container Image Testing

Analyze image build and testing:

1. **Build Process**
   - Dockerfile/Containerfile analysis
   - Multi-stage builds
   - Base image selection
   - Platform support (multi-arch)

2. **Runtime Testing**
   - Image startup validation
   - Functional testing (Testcontainers, etc.)
   - Deployment testing (Kind, Minikube)
   - Container health checks and readiness probes

**What We Check (Image Testing dimension, 10% weight):**
- Files: `Dockerfile`, `Containerfile`, `.dockerignore`, `docker-compose.yml`, `docker-compose.test.yml`
- Patterns: multi-stage builds (`FROM ... AS`), base image selection (`FROM ubi`, `FROM alpine`, `FROM golang`)
- CI grep: `testcontainers`, `kind load docker-image`, `docker run`, `podman run`
- Health: `HEALTHCHECK`, readiness/liveness probe definitions in K8s manifests
- Multi-arch: `--platform`, `docker buildx`, `manifest list`

### Step 7: Agent Rules Analysis

Check for existing Claude Code agent rules and test automation guidance:

1. **Check for Agent Rules**
   - Look for `CLAUDE.md` or `AGENTS.md` in root
   - Check for `.claude/` directory
   - Examine `.claude/rules/` for test creation rules
   - Review `.claude/skills/` for custom skills

2. **Analyze Test Automation Guidance**
   - Test creation rules (unit-tests.md, e2e-tests.md, etc.)
   - Testing standards documentation
   - Contract test guidelines
   - Mock test patterns

3. **Evaluate Rule Completeness**
   - Are rules comprehensive? (cover all test types)
   - Are rules up-to-date? (match current test patterns)
   - Are rules actionable? (specific patterns, examples, checklists)
   - Are rules framework-specific? (Jest, Cypress, Go testing, etc.)

4. **Gap Identification**
   - Missing test type rules
   - Outdated patterns
   - Lack of examples
   - No quality gates/checklists

**What We Check (Agent Rules dimension, 5% weight):**
- Files: `CLAUDE.md`, `AGENTS.md` (root), `.claude/rules/*.md`, `.claude/skills/*/SKILL.md`
- Directories: `.claude/`, `.claude/rules/`, `.claude/skills/`
- Content check: test creation rules (unit, e2e, integration), framework-specific examples, quality gate checklists
- Quality signals: actionable patterns (not just "write tests"), up-to-date framework references, coverage of all test types in the repo

### Step 8: Gap Analysis

Compare findings against gold standards:

1. **odh-dashboard comparison**
   - Multi-layer testing
   - Contract testing
   - Comprehensive CI/CD
   - Coverage enforcement
   - Comprehensive agent rules

2. **notebooks comparison**
   - Image testing strategy
   - Multi-architecture support
   - FIPS compatibility patterns

3. **Kubernetes best practices**
   - Operator testing patterns
   - CRD validation
   - Webhook testing

### Step 9: Generate Report

Create structured report with:

1. **Executive Summary**
   - Overall quality score (0-10)
   - Critical gaps
   - Top 3 recommendations

2. **Detailed Scorecard**
   - Score per dimension
   - Comparison table
   - Trend indicators

3. **Critical Gaps**
   - Missing coverage enforcement
   - E2E not automated
   - No PR-time build validation
   - Non-FIPS-compliant crypto usage

4. **Quick Wins** (High ROI, Low Effort)
   - Add codecov integration (2-4 hours)
   - Enable Dependabot for dependency alerts (1-2 hours)
   - Enable pre-commit hooks (1-2 hours)

5. **Prioritized Recommendations**
   - P0: Critical gaps (coverage, build integration, FIPS compliance)
   - P1: High-value improvements (E2E, contracts)
   - P2: Nice-to-have (performance tests, etc.)

6. **Implementation Guidance**
   - Example code snippets
   - Workflow templates
   - Configuration examples

## Step 10: Generate Reports (Markdown + HTML)

After completing the analysis, generate both markdown and HTML reports:

**First, extract the repository name from the URL:**
- For `https://github.com/owner/repo-name`, extract `repo-name`
- Use the last segment after the final `/` (e.g., `kube-rbac-proxy`, `hub`, `community-operators-prod`)
- Store this as the `{repo-name}` variable for use in filenames

1. **Save the Markdown Report**
   - **IMPORTANT**: Use Write tool with RELATIVE PATH (filename only, not absolute path)
   - Write the complete markdown analysis to a file: `quality-analysis-{repo-name}.md`
   - Example: `quality-analysis-kube-rbac-proxy.md` or `quality-analysis-hub.md`
   - DO NOT use absolute paths like `/Users/...` - use relative paths so permissions work
   - **CRITICAL**: Include YAML frontmatter at the top with all structured data
   - Include detailed markdown content after the frontmatter

2. **Automatically Generate HTML Report**
   - If Step 3c produced a coverage summary, append it to `quality-analysis-{repo-name}.md`
     before generating the HTML so both versions carry it.
   - Run the HTML generator using uv to ensure dependencies are available
   - **IMPORTANT**: Use relative paths (just filenames) so permissions work for all users
   - **IMPORTANT**: Replace `{repo-name}` with the actual extracted repository name
   ```bash
   uv run --with pyyaml python3 .claude/skills/quality-repo-analysis/html_generator.py \
     quality-analysis-{repo-name}.md \
     quality-report-{repo-name}.html
   ```
   - Example: `quality-analysis-kube-rbac-proxy.md` → `quality-report-kube-rbac-proxy.html`
   - Files will be written to the current working directory (project root)
   - This creates an interactive HTML page with:
     - Animated score circles
     - Color-coded severity indicators  
     - Collapsible sections
     - Responsive design
   - Note: `uv run --with pyyaml` ensures PyYAML is installed without requiring global installation

3. **Provide Summary**
   - Inform the user that both reports have been generated:
     - `quality-analysis-{repo-name}.md` - Detailed markdown for archiving (e.g., `quality-analysis-hub.md`)
     - `quality-report-{repo-name}.html` - Interactive visualization (e.g., `quality-report-hub.html`)
     - `quality-report-{repo-name}.html` - Interactive visualization for sharing
   - Provide the file paths so they can easily find the reports

## Output Format

**IMPORTANT**: Reports MUST include YAML frontmatter for structured data extraction. This enables reliable HTML report generation.

```markdown
---
repository: "owner/repo-name"
overall_score: 7.5
scorecard:
  - dimension: "Unit Tests"
    score: 8.0
    status: "Strong test coverage with Go testing framework"
  - dimension: "Integration/E2E"
    score: 9.0
    status: "Comprehensive E2E suite with multi-version testing"
  - dimension: "Build Integration"
    score: 4.0
    status: "No PR-time Konflux simulation or image validation"
  - dimension: "Image Testing"
    score: 6.0
    status: "Basic image builds but limited runtime validation"
  - dimension: "Coverage Tracking"
    score: 8.0
    status: "Codecov integration with enforcement"
  - dimension: "CI/CD Automation"
    score: 9.0
    status: "Well-organized workflows with caching"
  - dimension: "Static Analysis"
    score: 7.0
    status: "Good linting setup, missing FIPS checks and dependency alerts"
  - dimension: "Agent Rules"
    score: 2.0
    status: "No test automation guidance for AI agents"
critical_gaps:
  - title: "Missing PR-time build integration testing"
    impact: "Build failures discovered only after merge in Konflux"
    severity: "HIGH"
    effort: "8-12 hours"
  - title: "No container image runtime validation"
    impact: "Image startup issues not caught until deployment"
    severity: "HIGH"
    effort: "4-6 hours"
quick_wins:
  - title: "Enable Dependabot for automated dependency alerts"
    effort: "1-2 hours"
    impact: "Automated security and dependency updates with PR generation"
  - title: "Create basic agent rules for unit test patterns"
    effort: "2-3 hours"
    impact: "Improve AI-generated test quality and consistency"
recommendations:
  priority_0:
    - "Implement PR-time Konflux build simulation to catch build issues before merge"
    - "Add container runtime validation tests for all built images"
  priority_1:
    - "Add contract tests for API boundaries between components"
    - "Create comprehensive agent rules for test automation (.claude/rules/)"
  priority_2:
    - "Add performance regression testing for prediction endpoints"
    - "Implement chaos engineering tests for resilience"
---

# Quality Analysis: [Repository Name]

## Executive Summary
- Overall Score: X/10
- Key Strengths: ...
- Critical Gaps: ...
- Agent Rules Status: [Present/Missing/Incomplete]

## Quality Scorecard
| Dimension | Score | Status |
|-----------|-------|--------|
| Unit Tests | X/10 | ... |
| Integration/E2E | X/10 | ... |
| Build Integration | X/10 | ... |
| Image Testing | X/10 | ... |
| Coverage Tracking | X/10 | ... |
| CI/CD Automation | X/10 | ... |
| Static Analysis | X/10 | ... |
| Agent Rules | X/10 | ... |

## Critical Gaps
1. [Gap description]
   - Impact: ...
   - Severity: HIGH/MEDIUM/LOW
   - Effort: X hours

## Quick Wins
1. [Improvement description]
   - Effort: X hours
   - Impact: [description]
   - Implementation: [code example]

## Detailed Findings
### Unit Tests
[Analysis...]

### Integration/E2E Tests
[Analysis...]

### Build Integration
[Analysis...]

### Image Testing
[Analysis...]

### Coverage Tracking
[Analysis...]

### CI/CD Automation
[Analysis...]

### Static Analysis
#### Linting
[Linting config analysis...]

#### FIPS Compatibility
[FIPS scan results — non-compliant crypto imports, build tag status, base image analysis...]

#### Dependency Alerts
[Dependabot/Renovate configuration status...]

### Agent Rules
[Analysis of existing agent rules]
- **Status**: Present/Missing/Incomplete
- **Coverage**: Which test types have rules?
- **Quality**: Are rules comprehensive, up-to-date, actionable?
- **Gaps**: What's missing?
- **Recommendation**: Generate missing rules with /test-rules-generator

## Recommendations

### Priority 0 (Critical)
[Items...]

### Priority 1 (High Value)
[Items...]

### Priority 2 (Nice-to-Have)
[Items...]

## Comparison to Gold Standards
[Table comparing to odh-dashboard, notebooks, etc.]

## File Paths Reference
[Key configuration files analyzed]
```

## Key Files to Examine

### CI/CD
- `.github/workflows/*.yml`
- `.github/workflows/*.yaml`
- `Makefile` (test targets)
- `.gitlab-ci.yml` (if GitLab)
- `Jenkinsfile` (if Jenkins)

### Testing
- `*_test.go`, `*_test.py`, `*.spec.ts`, `*.test.ts`
- `test/`, `tests/` directories
- `e2e/`, `integration/` directories
- `pytest.ini`, `go.mod` (test dependencies)

### Code Quality / Static Analysis
- `.golangci.yaml`, `.golangci.yml`
- `.eslintrc.js`, `.eslintrc.json`, `eslint.config.*`
- `ruff.toml`, `.flake8`, `mypy.ini`
- `.pre-commit-config.yaml`
- `.github/dependabot.yml`
- `renovate.json`, `.renovaterc`, `.renovaterc.json`
- FIPS: source files importing `crypto/md5`, `crypto/des`, `crypto/rc4`
- FIPS: `Makefile`/CI for `-tags=fips`, `GOEXPERIMENT=boringcrypto`
- FIPS: `Dockerfile` base images (UBI vs alpine/debian)

### Container Images
- `Dockerfile`, `Containerfile`
- `docker-compose.yml`
- `.dockerignore`

### Coverage
- `.codecov.yml`, `codecov.yml`
- `.coveragerc`

### Agent Rules
- `CLAUDE.md`, `AGENTS.md` (root documentation)
- `.claude/` directory
- `.claude/rules/*.md` (test creation rules)
- `.claude/skills/` (custom skills)
- `docs/` (testing documentation)

## Special Considerations

### For Kubernetes Operators

- Check for envtest usage
- Verify CRD testing
- Review webhook validation tests
- Assess RBAC test coverage
- Check for multi-namespace testing

### For Web Applications

- Frontend test coverage
- API contract testing
- BFF (Backend for Frontend) tests
- Accessibility testing
- Performance testing

### For CLI Tools

- Command testing
- Integration tests
- Cross-platform testing
- Installation testing

## Error Handling

If repository is:
- **Private**: Request user to provide access or run locally
- **Very large**: Focus on key directories (`.github`, `test`, root configs)
- **Polyglot**: Analyze each language separately
- **Monorepo**: Analyze each component or aggregate

## Time Management

- Quick scan: 5-10 minutes (high-level only)
- Standard analysis: 15-20 minutes (detailed)
- Comprehensive: 20-30 minutes (with examples)

Adjust depth based on repository size and complexity.
