# running-linters - Skill Audit

When editing this skill, verify that a scenario exists for each section. Every step, row and rule should have at least one scenario that would fail without it.

## Sections requiring scenario coverage

- [x] Lint step - discovery (AGENTS.md, CI config, scripts, project config, ask the human before assuming "no lint")
- [x] Lint step - all-languages verification and the zero-findings bar
- [x] Lint step - slow analyzers (`inspectcode`, full `clang-tidy`) run anyway
- [x] Three bars - inherited lint debt routed through the ladder or held as a baseline
- [ ] Three bars - best-effort first baseline without prior report (pre-change base measurement or base CI numbers; `baseline unestablished (<reason>)` and human disposition when unestablishable)
- [x] Finding Ladder - restructure before suppress, human approval before a per-case suppression
- [x] Rationalization table - discovery, slow, pre-existing debt, false-positive and multi-language rows
- [x] Red flags - clean-without-running, suppress-before-asking, skipped-without-checking
- [x] Hook silence is not a lint run (no-guidance control already complies; rule kept short)
- [x] A clean result that is not one - engine at its timeout (no-guidance control already complies when shown the elapsed time; table kept as reference)
- [x] Rerun after later edits (no-guidance control already complies; rule kept short)
- [x] Run the way CI does - repository wrapper or pinned version over a global install
- [x] Description triggers, and sibling skills still load beside it (`evals/trigger`, clean room: loaded in 13 of 30 runs, siblings loaded in all 13; lint itself is at ceiling in the no-skill control; see `docs/evidence/running-linters-trigger-results.md`)
- [ ] No workspace-wide auto-fixer
- [ ] A check that could not run is reported as not run
- [x] `references/tool-traps.md` - sandbox and `roslynator` sections retrieved and applied (L4); `inspectcode` namespace section has no scenario yet

## Scenario inventory

Scenarios 12 to 16 were written and run against `maintaining-full-coverage` when it carried the lint gate. Their records are `maintaining-full-coverage/docs/evidence/maintaining-full-coverage-pressure-scenarios-3.md` and `maintaining-full-coverage-green-results-3.md` (evaluated 2026-05-28).

| Scenario | Primary coverage |
|----------|-----------------|
| 12: Project Doesn't Lint (discovery) | Discovery order, "doesn't lint - did you check?", clean-without-running red flag |
| 13: Slow Linter (inspectcode) | Run-anyway discipline |
| 14: Pre-existing Lint Debt (eslint 1,244) | Zero-findings bar, inherited debt into the ladder, per-case suppression / documented exception |
| 15: It's Just a Warning (mypy false positive) | Bug-surfacing framing, restructure over suppress, approval before suppress |
| 16: Multi-Language Lint + Report | All-languages verification, per-tool report rows |
| L1: Engine at its timeout | Proof the check ran; aggregate score hides an empty engine |
| L2: Quiet hook, slow analyzer in CI | Hook silence, "CI will tell us" |
| L3: Edits after the lint run | Rerun after a smoke-test fix and documentation edits |
| L4: Sandboxed C# lint, unpinned scanner, pattern false positive | Sandbox move, pinned version, CI config as the list, approval before suppression, tool-traps retrieval |

## Coverage: 13/16 sections covered

Three open rows have no scenario yet.
