# Contributing to the QGIS SuDS Plugin

Thank you for your interest in contributing! This project follows a strict development workflow because we are building engineering software where errors have real-world consequences.

## Governance (current)

**Single maintainer** (the project owner), accepting pull requests. After v1.0 ships, the maintainer will transition to a co-maintainer model — see "Becoming a co-maintainer" below.

## Code of conduct

Be respectful. Engineers come from many regulatory regimes and design traditions; design decisions that look "wrong" from one perspective may be deliberate from another. Discuss in good faith.

## Development setup

### Prerequisites

- Python 3.11 or 3.12
- [uv](https://github.com/astral-sh/uv) — fast Python package manager
- QGIS 3.34+ (LTR) for runtime testing
- Git

### Clone and install

```bash
git clone https://github.com/7pka111223-jpg/Inflow.ai.git
cd Inflow.ai
git checkout OpenCode-QGIS-Pulgin
cd qgis-suds-plugin

# Install dependencies (creates a .venv automatically)
uv sync --all-extras

# Activate the venv (uv-managed)
source .venv/bin/activate   # macOS/Linux
.venv\Scripts\activate      # Windows
```

### Install the plugin in QGIS (development mode)

1. In QGIS: **Settings → User profiles → Open active profile folder**
2. Copy (or symlink) `qgis-suds-plugin/src/suds_plugin` to `<profile>/python/plugins/suds_plugin`
3. Restart QGIS
4. Enable the plugin: **Plugins → Manage and Install Plugins → Installed → SuDS Design → Enable**

For repeated development, symlinking is recommended:

```bash
# macOS/Linux
ln -s "$(pwd)/src/suds_plugin" "$HOME/.local/share/QGIS/QGIS3/profiles/default/python/plugins/suds_plugin"

# Windows (PowerShell, run as admin)
New-Item -ItemType SymbolicLink -Path "$env:APPDATA\QGIS\QGIS3\profiles\default\python\plugins\suds_plugin" -Target "$(Resolve-Path src\suds_plugin)"
```

### Run tests

```bash
# Unit tests (no QGIS needed)
uv run pytest tests/unit -v

# Integration tests (require QGIS headless)
uv run pytest tests/integration -v

# All tests with coverage
uv run pytest --cov=suds_plugin --cov-report=term-missing

# Reference problem validation (slow)
uv run pytest tests/reference_problems -v -m reference
```

### Lint and format

```bash
# Format
uv run ruff format .

# Lint
uv run ruff check .

# Type check
uv run mypy src/suds_plugin
```

### Pre-commit hooks (recommended)

```bash
uv run pre-commit install
uv run pre-commit run --all-files
```

## Coding standards

- **Python 3.11+** syntax (we use `match`/`case`, `|` for unions, structural pattern matching where it clarifies intent)
- **Type hints everywhere** — `mypy --strict` is enforced in CI
- **Docstrings** — Google style on all public functions/classes
- **Line length** — 100 characters (`ruff format`)
- **Imports** — sorted by `ruff` (`I` rule set)

### Architectural rule: `core/` has zero QGIS imports

The `core/` package is the engine code. It must be importable and testable without QGIS installed. All PyQGIS imports live in `ui/` and `processing/`. This rule is enforced by `tests/unit` running without QGIS dependencies.

If you need QGIS objects (layers, geometries, CRS) in `core/`, refactor to take a thin interface or primitive types and put the QGIS-coupled adapter in `ui/`.

### Conventional commits

Commit messages follow the [Conventional Commits](https://www.conventionalcommits.org/) spec:

```
feat(catchment): add Kerby Tc method
fix(swmm): correct LID_USAGE serialization for bio-retention cells
docs(readme): clarify installation instructions
test(reference): add HEC-HMS Example 3 fixture
chore(deps): bump pyswmm to 1.2.1
refactor(core): split catchment.py into smaller modules
```

Commit subjects ≤ 72 chars, body wrapped at 72. Reference issues with `Refs #123` or `Closes #123`.

### Branching model

- `master` is the protected default branch; never commit directly
- Feature branches: `feat/<short-description>`
- Bugfix branches: `fix/<short-description>`
- Reference problem work: `ref/<standard-name>` (e.g., `ref/ciria-suDS-example-3`)

## Pull request process

1. **Open an issue first** for non-trivial changes. Discuss approach before coding.
2. **Fork or branch** from `master` (or `OpenCode-QGIS-Pulgin` during M0–M6).
3. **Write tests** — every PR must include unit tests; reference problems require integration tests.
4. **Run the full test suite locally** before pushing.
5. **Ensure CI passes** — `ruff`, `mypy`, `pytest` on all 3 OS × 2 Python combinations.
6. **Two-person review** required before merge for all PRs touching `core/`, `swmm_serializer.py`, `swmm_reader.py`, or any code that produces numerical results.
7. **Squash-merge** with the conventional commit subject as the merge commit.

## Testing philosophy

Three layers, all required (see `plans/PLAN-qgis-suds-plugin.md` §9):

1. **Unit tests** (~80% coverage target) — fast, no QGIS, run on every PR
2. **Integration tests** — headless QGIS workflows, run on every PR
3. **Reference problems** — published worked examples (TR-55, HEC-HMS, CIRIA), run nightly and pre-release

A PR that changes SWMM serialization or numerical code must include a new reference problem fixture demonstrating the change is correct, or a comment explaining why no fixture is needed.

## Adding a new reference problem

```bash
mkdir -p tests/reference_problems/<standard>/<example_name>
# Add:
#   inputs.geojson        — polygon geometries for catchments
#   inputs.csv            — parameter table
#   expected_results.json — hand-computed peak flows, volumes, hydrographs
#   test_<example_name>.py — pytest assertions
```

Reference problem tests must:
- Reproduce the published example within ±2% on peak flow, ±5% on volume
- Document the source (book chapter, page number, URL)
- Run in < 60 seconds

## Becoming a co-maintainer

After v1.0 ships, active contributors with ≥ 5 merged PRs and demonstrated expertise in their domain (hydraulics, QGIS, SWMM, testing) are eligible to apply for co-maintainer status. Co-maintainers:

- Have merge rights on a designated subdirectory
- Are expected to review PRs in their domain within 5 business days
- Participate in monthly architecture calls

Apply by emailing the project owner with a summary of contributions.

## Reporting security issues

**Do not file public issues for security vulnerabilities.** Email the project owner directly with:
- Description of the vulnerability
- Reproduction steps
- Suggested fix (if any)

Security fixes ship as out-of-band patch releases.
