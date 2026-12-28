# Run `just` to list the recipes. Install just with `uv tool install rust-just`.

set shell := ["bash", "-uc"]

# List all recipes.
list:
    @just --list --unsorted

# Install the project and all dev dependencies into .venv.
install:
    uv sync

# Update all packages in uv.lock.
update:
    uv sync --upgrade

# Lint and check formatting with ruff, and check that every variable has a type annotation.
lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run python scripts/check_annotations.py

# Auto-fix lint issues and reformat the code with ruff.
fmt:
    uv run ruff check --fix .
    uv run ruff format .

# Typecheck the code using ty.
typecheck:
    uv run ty check

# Run the tests on the oldest and newest supported Python versions, as CI does. Each version
# gets its own throwaway environment, so the project's .venv is untouched.
test flags="-n auto":
    uv run --isolated --no-group docs --python 3.11 pytest {{ flags }}
    uv run --isolated --no-group docs --python 3.14 pytest {{ flags }}

# Run mutatest2 on itself, on a random sample of locations. The first command records which
# lines the tests cover. The trials don't measure coverage, because a mutant that only lowers
# the coverage would fail the run and look detected. The first also records which test runs which
# line, so that trials run only the tests that reach the mutant. The second command checks that the tests pass
# without a mutant in the same conditions as in a trial. If they didn't, every mutant would look
# detected. --assert=plain stops pytest from compiling the plugin in mutatest2/pytest_plugin.py from
# its source, which would hide its mutants. Example: just mutate 20 --rseed 7
mutate locations="40" *flags:
    uv run pytest -q -m "not slow" --cov-fail-under=0 --cov-context=test
    PYTHONPYCACHEPREFIX=$(mktemp -d) uv run pytest -q -x -m "not slow" --no-cov -p no:cacheprovider --assert=plain
    uv run mutatest2 --jobs auto --src mutatest2 --nlocations {{ locations }} \
        --exclude mutatest2/__init__.py \
        --testcmds "pytest -q -x -m 'not slow' --no-cov -p no:cacheprovider --assert=plain" \
        {{ flags }}

# Run the benchmarks once and print their timings. Example: just bench "-k mutate"
bench flags="":
    uv run pytest benchmarks --no-cov {{ flags }}

# Time the benchmarks on another git ref and on the working tree, and print a Markdown table.
# Both sides run the working tree's benchmarks. Example: just bench-compare HEAD~3
bench-compare base="origin/main":
    #!/usr/bin/env bash
    set -euo pipefail
    head=$(pwd)
    mkdir -p .benchmarks
    base=$(mktemp -d)
    trap 'git worktree remove --force "$base"' EXIT
    git worktree add --quiet --detach "$base" "{{ base }}"
    # Before 5.0.0 the import name was `mutatest`. Rename it, or both sides would time the head.
    if [ ! -d "$base/mutatest2" ]; then
        mv "$base/mutatest" "$base/mutatest2"
        find "$base/mutatest2" -name '*.py' -exec sed -i 's/\bmutatest\b/mutatest2/g' {} +
    fi
    # The base comes first on the path, so its copy of the library is the one that is timed.
    for side in base head; do
        PYTHONPATH="${!side}" uv run pytest benchmarks --no-cov -p no:cacheprovider \
            --benchmark-json ".benchmarks/$side.json" >&2 \
            || echo "Some benchmarks failed on the $side side." >&2
    done
    uv run python benchmarks/compare.py .benchmarks/base.json .benchmarks/head.json

# Create website docs and serve on localhost.
docs:
    uv run mkdocs serve

# Build the sdist and the wheel.
build:
    uv build

# Remove cache and build files.
clean:
    rm -rf .hypothesis .coverage .benchmarks .mutatest2_cache site dist
    find . -name __pycache__ -type d -prune -not -path "./.venv/*" -exec rm -rf {} +

# Build the docs and push them to GitHub Pages. The Release workflow does this on every release; use
# this for manual redeploys.
publish:
    uv run mkdocs gh-deploy --force --strict

# Every merge to main releases a new patch version by itself (see .github/workflows/release.yml).
# For a minor or major release, such as a breaking change, run this, describe the version in
# CHANGELOG.md, and merge the new branch. That version is released as is, with no extra patch bump.
bump type="major":
    # Refuse to run with uncommitted changes.
    git diff --quiet && git diff --cached --quiet
    git fetch origin main
    git switch --detach origin/main
    uv version --bump {{ type }}
    git switch -c "release-`uv version --short`"
    git add pyproject.toml uv.lock
    git commit -m "Bump version to `uv version --short`"
    git push -u origin HEAD
