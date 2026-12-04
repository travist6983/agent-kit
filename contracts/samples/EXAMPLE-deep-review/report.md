# Codebase Review: shopfront

## Bottom Line
Not safe to run with real payments: F-01 and F-02 let an anonymous caller read the database and mark orders paid.

## Scorecard
| Dimension | Grade | Why |
|---|---|---|
| Security | F | F-01, F-02, F-03 |

## System Map
One process, SQLite, a payment provider calling back.

## Critical and High Findings
### F-01: SQL injection in product search
### F-02: Payment webhook trusts unsigned events
### F-03: Payment API secret committed
`app/config.py:8`, an API secret literal. Rotate it.

## Medium and Low Findings
| F-04 | Errors swallowed | app/orders.py:59 | Medium | correctness | Verified |

## Systemic Patterns
F-04.

## Tests and Dependencies Snapshot
One smoke test.

## Coverage Ledger
app full.

## Remediation Roadmap
Now: F-01, F-02, F-03.

## Open Questions
None.
