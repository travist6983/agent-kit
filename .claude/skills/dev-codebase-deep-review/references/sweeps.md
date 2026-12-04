# Sweeps: repo-wide searches for known-bad patterns

Sweeps make sure tier 3 code still gets checked for the worst mistakes. A hit is a lead, never a
finding: open the file, confirm it, and trace it to an entry point before it goes in the report.
Count hits per pattern; many confirmed hits of one kind become one pattern finding.

Exclude vendored, generated and build directories from every search (`node_modules`, `bin`,
`obj`, `dist`, `build`, `.next`, `wwwroot/lib`, `packages`, `*.min.js`, migrations snapshots
that are generated). With git, `git grep -n -E '<pattern>' -- <pathspec>` respects ignores for free.

## Every stack

| Lead | Search |
|---|---|
| Secrets | `(?i)(api[_-]?key|secret|passw(or)?d|pwd|token|connectionstring|private[_-]?key)\s*[:=]`, `AKIA[0-9A-Z]{16}`, `-----BEGIN [A-Z ]*PRIVATE KEY`, `sk_live_`, `xox[baprs]-`. Also config files that look like env dumps: `*.config`, `appsettings*.json`, `.env*` tracked by git (`git ls-files | grep -iE '\.env|settings|\.config$'`). Never copy a value. |
| TLS off | `rejectUnauthorized:\s*false`, `NODE_TLS_REJECT_UNAUTHORIZED`, `verify=False`, `ServerCertificateValidationCallback`, `ServerCertificateCustomValidationCallback`, `TrustServerCertificate=True` (judge in context) |
| Wildcard CORS | `origin:\s*['"]\*`, `allow_origins=\[?"\*"`, `AllowAnyOrigin` with credentials |
| Weak crypto / randomness | `md5`, `sha1` for passwords; `Math.random` / `random.random` / `new Random(` for tokens, codes, reset links |
| Swallowed errors | `catch\s*\([^)]*\)\s*\{\s*\}`, `except:\s*$`, `except Exception:\s*pass`, `Catch ex As Exception\s*$` followed by nothing, `On Error Resume Next` |
| Debug leftovers | `debug\s*=\s*True`, `<compilation debug="true"`, `customErrors mode="Off"`, test or seed endpoints in route tables, request bodies in log calls |
| Escape hatches | `# type: ignore`, `noqa`, `eslint-disable`, `@ts-ignore`, `as any`, `#pragma warning disable`, `$FlowFixMe` |
| Markers | `TODO|FIXME|HACK|XXX` (count; read the ones in tier 1 files) |

## Python (FastAPI, SQLAlchemy, Alembic)

- Raw SQL: `text\(f["']`, `execute\(f["']`, `\.format\(` inside a query string, `%` formatting into SQL
- Shell and eval: `subprocess.*shell=True`, `os.system`, `eval\(`, `exec\(`, `pickle.loads`, `yaml.load\(` without SafeLoader
- Auth on routes: list every `@router.(get|post|put|patch|delete)` and check each has the auth
  dependency (`Depends(...)`) the app uses; then check the handler filters by the caller's tenant or
  store, not just by the id in the path
- Mass assignment: `**payload.dict()` / `model_dump()` straight into an ORM constructor or `update()`
- Sessions: a session or connection opened outside a context manager; a background job reusing a request session
- Alembic: `op.drop_`, `op.alter_column(... nullable=False)` on a populated table without a backfill, data migrations with no downgrade
- Webhooks (SMS, email, payments): signature verification before any write; idempotency key on the stored event

## JavaScript and TypeScript (Node: Koa, Express, Knex; React; Vue)

- Raw SQL: `knex.raw\(` / `.whereRaw\(` / `.joinRaw\(` with a template literal or `+`, `sequelize.query\(` with interpolation
- Shell and eval: `child_process`, `exec\(`, `execSync`, `eval\(`, `new Function\(`, `vm.runIn`
- HTML sinks: `dangerouslySetInnerHTML`, `innerHTML\s*=`, `v-html`, `document.write`, server-rendered state embedded with `JSON.stringify` into a `<script>` without escaping `<`
- Auth on routes: every router mount and the middleware in front of it; routes registered before the auth middleware; internal-only endpoints (for a back-office app) reachable from the public host
- Object access: handlers that load by `ctx.params.id` / `req.params.id` without scoping to the session's user, store or company
- Mass assignment: `ctx.request.body` / `req.body` passed whole to `insert` / `update`
- SSRF and redirects: `fetch(` / `axios(` / `request(` with a URL from input; `ctx.redirect(` / `res.redirect(` with an input URL
- Prototype pollution: deep merge of request bodies (`lodash.merge`, `_.defaultsDeep`, hand-written merges)
- EOL: `.nvmrc` / `engines` below the current Node LTS; React 15 and similar are findings in `dependencies`, with the upgrade cost in `effort`
- Audit: `npm audit --omit=dev --json` only if `node_modules` is already present; never `npm install`

## .NET (C#, Blazor, EF Core, Hangfire) and legacy VB.NET WebForms

- Raw SQL: `FromSqlRaw\(` / `ExecuteSqlRaw\(` with `$"` or `+`; `SqlCommand(` built with `&` or `+`; `String.Format` into a `CommandText`; inline SQL in `.aspx.vb` / `.vb` code-behind
- Authorization: Blazor pages and API controllers without `[Authorize]` (or a fallback policy in
  `Program.cs`), `[AllowAnonymous]` on anything that writes; WebForms pages that check the role in
  `Page_Load` only on first load (`If Not IsPostBack`) or not at all; `<location>` blocks in `web.config`
- Hangfire: the dashboard (`UseHangfireDashboard`) and its authorization filter; jobs that are not idempotent under retry
- WebForms: `ValidateRequest="false"`, `EnableEventValidation="false"`, `ViewStateMac` off, `Response.Write(` of input, `<%= %>` (unencoded) instead of `<%: %>`, `Server.MapPath(` with input
- Config: connection strings and API keys in committed `web.config`, `*.config` transforms and
  `appsettings*.json`; `machineKey` committed; the same secret shared between two apps (one leak is two)
- Deserialization: `BinaryFormatter`, `LosFormatter`, `ObjectStateFormatter`, `JavaScriptSerializer` with a type resolver, `TypeNameHandling` not `None`
- Money: `Double` / `Single` / `float` / `double` for prices, totals, tax; `Math.Round` without a `MidpointRounding`
- Integration clients (ERP, payments, tax, storefront APIs): timeouts set, retries bounded, failures surfaced rather than logged and dropped, credentials from config not code
- EOL: .NET Framework 4.8 is supported but frozen; WebForms has no path forward — a takeover review states the migration status, it does not file every page as a finding
- Audit: `dotnet list package --vulnerable` only if the SDK and a restore are already present
