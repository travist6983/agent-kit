# Codebase Review: [repository]

**Date:** [date]  **Commit:** [sha]  **Scope:** [whole repo or path]  **Focus:** [focus or "all dimensions"]  **Reason:** [stated or assumed]

## Bottom Line
[3 to 5 sentences. Overall health, the single biggest risk, and a plain recommendation. Lead with the worst news.]

## Scorecard
| Dimension | Grade | Why |
|-----------|-------|-----|
| Security | [A to F, "(provisional)" when sampled] | [one line] |
| Data integrity | | |
| Correctness | | |
| Performance | | |
| Reliability and operations | | |
| Dependencies | | |
| Testing | | |
| Maintainability | | |

## System Map
[Components, data stores, integrations, auth model, trust boundaries, the flows traced. Short.]

## Critical and High Findings
| ID | Finding | Location | Severity | Confidence | Effort |
|----|---------|----------|----------|------------|--------|
| F-01 | [title] | [file:line] | Critical | Verified | S / M / L |

### F-01: [title]
- **Where:** [file:line, plus other affected locations]
- **What:** [what the code does]
- **Why it matters:** [the concrete scenario that goes wrong, and how it is reached]
- **Fix:** [specific change, with a short code example when it helps]
- **Confidence:** [Verified / Likely, what the independent check confirmed or could not]

## Medium and Low Findings
| ID | Finding | Location | Severity | Category | Confidence |
|----|---------|----------|----------|----------|------------|

## Systemic Patterns
[Habits that recur: what, how many places, representative locations, the one change that addresses the habit. Each is a finding id.]

## Tests and Dependencies Snapshot
[Suite status (ran or not, and why), coverage of the critical flows, end-of-life or vulnerable dependencies.]

## What Looks Good
[Specific strengths worth keeping. Omit the section if there is nothing real to say.]

## Coverage Ledger
| Area | Tier | Files | Approx. lines | Depth | Notes |
|------|------|-------|---------------|-------|-------|
| [dir or module] | 1 | [n] | [n] | Full / Key paths / Sampled / Not reviewed | [why] |

**Excluded:** [vendored, generated, build output]
**Not run:** [tests, audit tools, or checks that could not be run, and why]

## Remediation Roadmap
**Now (this week):** [finding ids]
**Next (this quarter):** [finding ids and pattern fixes]
**Later:** [structural improvements]

## Open Questions
[Things only the team can answer that would change a finding or a grade.]
