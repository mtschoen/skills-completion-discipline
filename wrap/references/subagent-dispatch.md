# Phase 3b/3c subagent dispatch

Part of the `wrap` skill: how the orchestrator buckets repos, briefs the per-repo subagents, and reviews what they return. Read it before dispatching 3b/3c subagents; on the inline path (SKILL.md Phase 3, "Inline path") it does not apply.

## Bucketing

Cap at 4 subagents to avoid first-turn cache-miss overhead. The most-edited repo (where the bulk of the session's work happened) gets its own subagent. Remaining repos are bucketed by weight; a subagent assigned multiple light repos still wins on cost because it does the verbose tool work in its own context, just sequentially across its assigned repos.

## Brief structure

The Agent tool's prompt is the only channel from orchestrator to subagent. Load it with session-grounded pointers rather than expecting the subagent to rediscover them. A few sharp pointers beat an exhaustive briefing - too much in the prompt dilutes attention.

For each subagent (per repo or per bucket), the prompt should include:

1. **Why this repo is in scope** - one sentence from the orchestrator's recall, e.g. *"This session refactored the auth middleware and added two new test files; that's why this repo is in the wrap."*
2. **Pre-flagged hotspots** - specific files, plan paths, or directories the orchestrator already half-noticed and wants the subagent to look at first, e.g. *"Pay particular attention to `plans/auth-rewrite.md` (likely completed this session), the untracked `notes/scratch-2.md` (looks like loose-thread material), and check whether `AGENTS.md` mentions the deprecated `validateSession` helper - we removed it."* This is the "leading content" that converts the subagent from "explore cold" to "verify these specific suspicions and surface anything else nearby."
3. **3a drafts already produced for this repo** - so the subagent can cross-reference and not duplicate, e.g. *"The orchestrator has already drafted these per-project memory items: [list]. If your 3b/3c findings overlap, flag the duplication rather than re-drafting."*
4. **What to do** - *"Follow `references/plan-classification.md` for 3b and `references/hygiene-checklist.md` for 3c. Return findings (not actions) - the orchestrator will assemble the user-approval batch and dispatch executors after approval."*
5. **Return schema** - match `references/finding-schema.md`. Also include a short repo-level summary fragment (commits expected, plans found by state, hygiene findings count) for Phase 4 to stitch into the final summary.

## Review and combine

When subagents return, review each subagent's findings against your own knowledge of the session. This is the choke point where the orchestrator's judgment earns its keep:

- *"Did the subagent miss something I noticed during the session?"* - if yes, add it.
- *"Is this finding actually worth surfacing, or is it noise?"* - drop noise.
- *"Does this classification feel right given how the session actually went?"* - override if not.
