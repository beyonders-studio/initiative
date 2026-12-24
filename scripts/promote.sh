#!/bin/bash
set -euo pipefail

# ── Colors ───────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# ── Globals ──────────────────────────────────────────────────────────────────
MODE=""              # promote | rollback | docs
ROLLBACK_VERSION=""
DRY_RUN=false
AUTO_CONFIRM=false
CLEANUP_BRANCH=""
ALLOWED_OWNERS=("jordandrako" "LeeJMorel")
DATE=$(date +%Y-%m-%d)

# ── Helpers ──────────────────────────────────────────────────────────────────
die()  { echo -e "${RED}ERROR: $*${NC}" >&2; exit 1; }
warn() { echo -e "${YELLOW}$*${NC}"; }
info() { echo -e "${GREEN}$*${NC}"; }
dim()  { echo -e "${DIM}$*${NC}"; }

cleanup() {
    if [[ -n "$CLEANUP_BRANCH" ]]; then
        warn "Cleaning up branch $CLEANUP_BRANCH..."
        git checkout dev 2>/dev/null || git checkout main 2>/dev/null || true
        git branch -D "$CLEANUP_BRANCH" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

confirm() {
    if $AUTO_CONFIRM; then return 0; fi
    local msg="${1:-Continue?}"
    read -rp "$(echo -e "${YELLOW}${msg} [y/N]: ${NC}")" ans
    [[ "$ans" =~ ^[Yy]$ ]]
}

# ── Usage ────────────────────────────────────────────────────────────────────
usage() {
    cat <<'EOF'
Usage: scripts/promote.sh [OPTIONS]

Promotes dev to main without a release, rolls a release back, or promotes
the docs alone, each through a pull request. Releases, and backports into
them, are Actions → Release (CONTRIBUTING.md, "Releases (Maintainers)").

Options:
  --rollback           Revert a release on main
  --version X.Y.Z      With --rollback: the release to revert (default: the latest)
  --docs               Promote ONLY the docs (docs/ + zensical.toml) to main —
                       no app code, no version bump, no changelog
  --dry-run           Show what would happen without making changes
  -y                   Auto-confirm prompts
  -h, --help           Show this help

Examples:
  scripts/promote.sh                        # Promote dev to main (no release)
  scripts/promote.sh --dry-run              # Preview what would be promoted
  scripts/promote.sh --rollback            # Revert the latest release
  scripts/promote.sh --rollback --version 0.29.1  # Revert a specific release
  scripts/promote.sh --docs                 # Promote docs-only changes to main
  scripts/promote.sh --docs --dry-run       # Preview the docs that would be promoted
EOF
}

# ── Argument parsing ─────────────────────────────────────────────────────────
parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --patch|--minor|--major|--cherry-pick|--force-native)
                die "$1 moved to Actions → Release, which cuts releases and backports into them" ;;
            --version)
                ROLLBACK_VERSION="${2:-}"
                [[ -z "$ROLLBACK_VERSION" ]] && die "--version requires an argument (X.Y.Z)"
                shift 2
                ;;
            --rollback) MODE="rollback"; shift ;;
            --docs)     MODE="docs"; shift ;;
            --dry-run)  DRY_RUN=true; shift ;;
            -y)         AUTO_CONFIRM=true; shift ;;
            -h|--help)  usage; exit 0 ;;
            *)          die "Unknown option: $1" ;;
        esac
    done

    MODE="${MODE:-promote}"
    if [[ -n "$ROLLBACK_VERSION" && "$MODE" != rollback ]]; then
        die "--version names the release --rollback reverts"
    fi
}

# ── Pre-flight checks ───────────────────────────────────────────────────────
preflight() {
    echo -e "${BOLD}Pre-flight checks${NC}"
    echo "─────────────────────────────────────"

    # gh CLI
    command -v gh &>/dev/null || die "gh CLI not found — install from https://cli.github.com"
    gh auth status &>/dev/null || die "gh CLI not authenticated — run 'gh auth login'"
    info "  gh CLI authenticated"

    # Clean working directory
    [[ -z "$(git status --porcelain)" ]] || die "Working directory not clean — commit or stash changes"
    info "  Working directory clean"

    # Fetch latest
    git fetch origin --quiet
    info "  Fetched latest from origin"

    # Check code owner: whoever runs it, or in the Release workflow whoever
    # started this attempt of the run, a re-run included (the app's token
    # belongs to no user).
    local login
    if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
        login="${GITHUB_TRIGGERING_ACTOR:-${GITHUB_ACTOR:?}}"
    else
        login=$(gh api user --jq '.login' 2>/dev/null) || die "Could not determine GitHub user"
    fi
    local is_owner=false
    local login_lower
    login_lower=$(echo "$login" | tr '[:upper:]' '[:lower:]')
    for owner in "${ALLOWED_OWNERS[@]}"; do
        if [[ "$(echo "$owner" | tr '[:upper:]' '[:lower:]')" == "$login_lower" ]]; then
            is_owner=true
            break
        fi
    done
    $is_owner || die "User '$login' is not a code owner (allowed: ${ALLOWED_OWNERS[*]})"
    info "  Code owner: $login"

    echo ""
}

check_branch_sync() {
    local branch="$1" remote="origin/$1"

    # Check local branch exists
    git rev-parse --verify "$branch" &>/dev/null \
        || die "Local branch '$branch' not found"

    # Check remote branch exists
    git rev-parse --verify "$remote" &>/dev/null \
        || die "Remote branch '$remote' not found"

    local local_sha remote_sha
    local_sha=$(git rev-parse "$branch")
    remote_sha=$(git rev-parse "$remote")

    if [[ "$local_sha" != "$remote_sha" ]]; then
        die "Local '$branch' ($local_sha) is out of sync with '$remote' ($remote_sha) — pull or push first"
    fi
    info "  $branch synced with origin"
}

check_ci_passing() {
    local branch="$1"
    dim "  Checking CI status on $branch..."
    local status
    status=$(gh api "repos/{owner}/{repo}/commits/$branch/status" --jq '.state' 2>/dev/null) || true

    case "$status" in
        success) info "  CI passing on $branch" ;;
        pending) warn "  CI is still running on $branch — proceed with caution" ;;
        failure) die "CI is failing on $branch — fix before promoting" ;;
        *)
            # Fall back to check-runs if commit status API has no data
            local conclusion
            conclusion=$(gh api "repos/{owner}/{repo}/commits/$branch/check-runs" \
                --jq '[.check_runs[].conclusion] | if length == 0 then "none" elif all(. == "success") then "success" elif any(. == "failure") then "failure" else "pending" end' 2>/dev/null) || true
            case "$conclusion" in
                success) info "  CI passing on $branch" ;;
                none)    warn "  No CI checks found on $branch — proceed with caution" ;;
                pending) warn "  CI is still running on $branch — proceed with caution" ;;
                failure) die "CI is failing on $branch — fix before promoting" ;;
            esac
            ;;
    esac
}

# ── Show commits ─────────────────────────────────────────────────────────────
show_commits() {
    local base="$1" head="$2"
    local count
    count=$(git rev-list --count "$base".."$head" 2>/dev/null) || count=0

    if [[ "$count" -eq 0 ]]; then
        die "No commits to promote ($base is up to date with $head)"
    fi

    echo -e "${BOLD}Commits to promote ($count):${NC}"
    git log --oneline --no-decorate -30 "$base".."$head"
    if [[ "$count" -gt 30 ]]; then
        dim "  ... and $((count - 30)) more"
    fi
    echo ""
}

# ── Modes ────────────────────────────────────────────────────────────────────
do_promote() {
    echo -e "${BOLD}Mode: Promote dev → main${NC}"
    echo "═══════════════════════════════════════"
    echo ""

    preflight
    check_branch_sync "dev"
    check_branch_sync "main"
    check_ci_passing "dev"
    echo ""

    show_commits "origin/main" "origin/dev"

    if $DRY_RUN; then
        info "Dry run complete — no changes made."
        return
    fi

    local branch="promote/$DATE"
    confirm "Create branch '$branch' and open PR to main?" || { echo "Aborted."; exit 0; }

    CLEANUP_BRANCH="$branch"
    git checkout -b "$branch" origin/dev
    git push -u origin "$branch"
    CLEANUP_BRANCH=""

    local pr_url
    pr_url=$(gh pr create \
        --base main \
        --head "$branch" \
        --title "Promote dev to main ($DATE)" \
        --body "$(cat <<EOF
## Summary
- Promotes current \`dev\` branch to \`main\`
- No version bump (code promotion only)

## Commits
$(git log --oneline -20 origin/main..HEAD)
EOF
)")

    info "PR created: $pr_url"
    git checkout dev
}

do_rollback() {
    echo -e "${BOLD}Mode: Rollback${NC}"
    echo "═══════════════════════════════════════"
    echo ""

    preflight
    check_branch_sync "main"
    echo ""

    # Determine which version to roll back
    local target_tag
    if [[ -n "$ROLLBACK_VERSION" ]]; then
        target_tag="v$ROLLBACK_VERSION"
        git rev-parse "$target_tag" &>/dev/null || die "Tag $target_tag not found"
    else
        target_tag=$(git describe --tags --abbrev=0 origin/main 2>/dev/null) \
            || die "No tags found on main"
    fi

    info "  Rolling back: $target_tag"

    # Find the merge commit for this tag on main
    local tag_sha merge_sha
    tag_sha=$(git rev-parse "$target_tag")

    # The tag points to a commit; find the merge commit on main that introduced it
    merge_sha=$(git log --merges --ancestry-path --oneline "${tag_sha}^..origin/main" \
        --format="%H" 2>/dev/null | tail -1)

    # If no merge commit found, the tag commit itself might be on main
    if [[ -z "$merge_sha" ]]; then
        # Check if the tagged commit is directly on main (fast-forward merge)
        if git merge-base --is-ancestor "$tag_sha" origin/main 2>/dev/null; then
            # Look for the most recent merge commit before the tag
            merge_sha=$(git log --merges --oneline origin/main --format="%H" \
                -1 --ancestry-path "$tag_sha^..origin/main" 2>/dev/null) || true
        fi
    fi

    # Last resort: try to find the merge commit that has the tag as a parent
    if [[ -z "$merge_sha" ]]; then
        merge_sha=$(git log --merges --oneline origin/main --format="%H" \
            --grep="release/$(echo "$target_tag" | sed 's/^v/v/')" 2>/dev/null | head -1) || true
    fi

    # If still nothing, use the tag commit itself
    if [[ -z "$merge_sha" ]]; then
        merge_sha="$tag_sha"
        warn "  Could not find merge commit — will revert the tagged commit directly"
    else
        info "  Merge commit: $(git log --oneline -1 "$merge_sha")"
    fi

    local branch="rollback/$target_tag"

    if $DRY_RUN; then
        echo -e "Would create branch ${CYAN}$branch${NC} from origin/main"
        echo "Would revert commit: $(git log --oneline -1 "$merge_sha")"
        info "Dry run complete — no changes made."
        return
    fi

    confirm "Revert $target_tag on main via '$branch'?" || { echo "Aborted."; exit 0; }

    CLEANUP_BRANCH="$branch"
    git checkout -b "$branch" origin/main

    # Revert — use -m 1 for merge commits, plain revert for non-merge
    if git cat-file -p "$merge_sha" | grep -q "^parent.*parent"; then
        git revert -m 1 --no-edit "$merge_sha"
    else
        git revert --no-edit "$merge_sha"
    fi

    git push -u origin "$branch"
    CLEANUP_BRANCH=""

    local pr_url
    pr_url=$(gh pr create \
        --base main \
        --head "$branch" \
        --title "Rollback $target_tag" \
        --body "$(cat <<EOF
## Summary
Reverts the release **$target_tag** on main.

## Reverted commit
\`$(git log --oneline -1 "$merge_sha")\`

## Follow-up
- [ ] Investigate the issue on \`dev\`
- [ ] Fix and create a new patch release when ready
EOF
)")

    info "PR created: $pr_url"
    echo ""
    warn "Remember: follow up with a patch release after fixing the issue on dev."
    git checkout dev
}

# ── Docs-only promotion ──────────────────────────────────────────────────────
# The documentation site that gets promoted on its own. zensical.toml is the docs
# build config (nav/theme), so it travels with docs/ to keep main's build coherent.
DOCS_PATHS=("docs" "zensical.toml")

# Sync just the docs site from dev to main via a PR — no app code, no version bump,
# no changelog. Deletions inside docs/ are captured too, so main's docs tree ends up
# matching dev's exactly.
do_docs() {
    echo -e "${BOLD}Mode: Promote docs → main${NC}"
    echo "═══════════════════════════════════════"
    echo ""

    preflight
    check_branch_sync "dev"
    check_branch_sync "main"
    echo ""

    # Anything to promote?
    if git diff --quiet "origin/main" "origin/dev" -- "${DOCS_PATHS[@]}"; then
        die "No documentation changes between main and dev (${DOCS_PATHS[*]})"
    fi

    echo -e "${BOLD}Documentation changes (main → dev):${NC}"
    git diff --stat "origin/main" "origin/dev" -- "${DOCS_PATHS[@]}"
    echo ""

    if $DRY_RUN; then
        info "Dry run complete — no changes made."
        return
    fi

    confirm "Open a docs-only PR to main (no app code, no version bump)?" || { echo "Aborted."; exit 0; }

    local branch="docs/$DATE"
    CLEANUP_BRANCH="$branch"
    git checkout -b "$branch" origin/main

    # Make docs/ match dev exactly (added, changed AND removed files), then bring in
    # the docs build config.
    rm -rf docs
    git checkout origin/dev -- docs
    git checkout origin/dev -- zensical.toml
    git add -A docs zensical.toml

    # Safety net: refuse if anything outside the docs site got staged.
    local stray
    stray=$(git diff --cached --name-only | grep -vE '^docs/|^zensical\.toml$' || true)
    [[ -n "$stray" ]] && die "Refusing — non-docs files are staged:\n$stray"

    if git diff --cached --quiet; then
        die "No documentation changes to commit"
    fi

    git commit -m "docs: sync documentation to main ($DATE)"
    git push -u origin "$branch"
    CLEANUP_BRANCH=""

    local pr_url
    pr_url=$(gh pr create \
        --base main \
        --head "$branch" \
        --title "Docs update ($DATE)" \
        --body "$(cat <<EOF
## Summary
- Syncs the documentation site (\`docs/\` + \`zensical.toml\`) from \`dev\` to \`main\`.
- **Docs only** — no app code, no version bump, no changelog stamp.

## Changed files
$(git diff --stat "origin/main"..HEAD -- "${DOCS_PATHS[@]}")
EOF
)")

    info "PR created: $pr_url"
    info "Merging republishes the docs site (GitHub Pages) from main."
    git checkout dev
}

# ── Main ─────────────────────────────────────────────────────────────────────
main() {
    # Ensure we're at the repo root
    cd "$(git rev-parse --show-toplevel)" || die "Not in a git repository"

    parse_args "$@"

    echo ""
    case "$MODE" in
        promote)  do_promote ;;
        rollback) do_rollback ;;
        docs)     do_docs ;;
        *)        die "Unknown mode: $MODE" ;;
    esac
}

main "$@"
