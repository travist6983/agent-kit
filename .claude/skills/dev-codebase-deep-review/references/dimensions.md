# The eight dimensions

Read each tier against these. Skip a dimension only when it truly does not apply, and say so in
the notes. The category names here are the `category` values in findings.json.

## security
- Injection: SQL, command, template, LDAP, NoSQL
- XSS and unsafe HTML sinks, CSRF, open redirects, SSRF, path traversal
- Authentication: password hashing, session and token handling, reset flows, MFA
- Authorization on every endpoint: missing checks, object-level access (can user A fetch user
  B's record by changing an id), tenant isolation (store, company, white-label), mass assignment
- Secrets in code, config, or git history (`git log -p -S` on a suspect name, read only)
- Insecure deserialization, unsafe file upload handling
- CORS, security headers, cookie flags, TLS verification disabled
- Rate limiting and abuse controls on sensitive endpoints (login, reset, inbound SMS/email, webhooks)
- Sensitive data in logs, error messages, or analytics

## data-integrity
- Missing transactions around multi-step writes
- Constraints enforced only in application code
- Migration safety: destructive changes, locks on large tables, no rollback path
- Idempotency of retried operations, queue jobs and webhook handlers
- Money stored or computed as floats; tax, discount and rounding order; timezone and date handling
- Two stores holding the same fact (a sync job, a dual write) and what happens when one write fails

## correctness
- Edge cases: empty, null, zero, very large, duplicate, out-of-order
- Race conditions and concurrency (two tabs, two workers, a retried request)
- Swallowed errors, catch-all handlers, errors that lose context
- Off-by-one, boundary validation, type safety holes
- State machines with unreachable or unguarded transitions (order status, message status, opt-out)

## performance
- N+1 queries, unbounded queries, missing pagination
- Missing indexes for the queries the code actually runs
- Quadratic work in hot paths, large allocations, blocking I/O in request paths
- Resource leaks: connections, file handles, listeners, timers
- Caching that is missing, or present and never invalidated

## reliability
- Timeouts, retries with backoff, behaviour when a dependency is down
- Graceful shutdown, health checks, job retry and dead-letter handling
- Logging, metrics, error reporting: could you diagnose an outage from what is emitted
- Environment separation, config drift, feature flags
- Deploy and rollback path, CI gates that actually block bad merges

## dependencies
- End-of-life runtimes and frameworks, abandoned packages
- Known vulnerabilities (the ecosystem's audit tool, if already installed; offline flags where they exist)
- Unpinned versions, missing lockfile, duplicate libraries doing the same job
- License risk where it matters

## testing
- Which tier 1 code has tests and which has none
- Test quality: real assertions or smoke only, heavy mocking that hides behaviour
- Integration and end-to-end coverage of the critical flows traced in the map
- Whether the suite passes, how long it takes, and whether CI enforces it

## maintainability
- Coupling, layering violations, oversized modules and functions
- Duplication and inconsistent patterns for the same job
- Dead code, unused dependencies, stale feature flags
- Naming and documentation for non-obvious logic
- Onboarding: can a new developer get it running from the README alone
- Knowledge concentration: areas only one person has touched (`git shortlog -sn -- <path>`)
