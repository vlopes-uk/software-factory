# Stack profile: .NET + React on Azure, separate GitHub repos

Every factory role reads this file. These are the **fixed** choices. Only the decisions listed under "Decided per project" get an ADR.

## Repositories (see `.factory/config.json`)

| Key | Holds | Issues there | PRs there |
| --- | --- | --- | --- |
| `product` | `docs/factory/**`, `.factory/**`, `contracts/openapi.yaml` (a copy published from the architecture docs) | epics, stories | spec changes only |
| `api` | the .NET solution, API tests, `infra/` for the API | `be` tasks | backend code |
| `web` | the React app, component and e2e tests, `infra/` for the SPA | `fe` tasks | frontend code |

- Issue references always use the full form, `owner/repo#N`, because they cross repos.
- Local clones sit at the paths given in `config.json` (`api.path`, `web.path`), relative to the product repo. The default is siblings: `../<name>`.

## The contract is the glue

- `docs/factory/02-architecture/openapi.yaml` (OpenAPI 3.1) is the **binding API contract**, written by the Architect and approved with the architecture phase.
- **API** implements it. An integration test loads the app with `WebApplicationFactory`, fetches the generated document (`Microsoft.AspNetCore.OpenApi`, served at `/openapi/v1.json`), and fails if any path, method, status code or schema in the contract is missing or different.
- **Web** never hand-writes API types. `npm run gen:api` runs `openapi-typescript` on the vendored `contracts/openapi.yaml` and writes `src/api/schema.d.ts`. That file is **generated, gitignored and never committed**; `predev`, `pretypecheck`, `pretest` and `prebuild` scripts regenerate it, so it can never conflict. It uses `openapi-fetch` as the typed client. Before the backend lands, the web app mocks the contract with MSW.
- **Vendored contract copies** (`contracts/openapi.yaml` in the api and web repos) change **only in a dedicated sync-contract task** (`npm run contract:sync` in web, a plain copy in api), which the planner creates whenever the contract changes. Feature tasks depend on it and never touch `contracts/`.
- Changing the contract means changing the architecture phase, which goes through re-approval.

## Backend (`api` repo)

- **.NET 10 (LTS)**, C# latest, `<Nullable>enable</Nullable>`, `<TreatWarningsAsErrors>true</TreatWarningsAsErrors>`, file-scoped namespaces.
- ASP.NET Core Web API. The Architect chooses minimal APIs or controllers in an ADR; the default is minimal APIs with endpoint groups per feature.
- **Features self-register, so parallel tasks never edit the same central file.** Each feature folder has a `<Feature>Endpoints : IEndpointGroup` (and, if needed, a `<Feature>Module : IServiceModule` for DI). `Program.cs` calls `builder.Services.AddFeatureModules()` and `app.MapEndpointGroups()`, which discover them by assembly scanning; validators come from `AddValidatorsFromAssemblyContaining<Program>()` and EF configurations from `ApplyConfigurationsFromAssembly`. A feature task never edits `Program.cs`.
- The default layout is vertical slices:
  ```
  src/<Product>.Api/            Program.cs (no per-feature lines), Features/<Feature>/{Endpoints,Module,Requests,Handlers,Validators}.cs
  src/<Product>.Domain/         entities, value objects, domain rules (no framework deps)
  src/<Product>.Infrastructure/ EF Core DbContext, migrations, external clients
  tests/<Product>.UnitTests/
  tests/<Product>.IntegrationTests/
  ```
  The Architect may switch to Clean Architecture via an ADR.
- Validation uses FluentValidation. Errors are RFC 9457 `ProblemDetails`, with validation errors as `ValidationProblemDetails`.
- Persistence is **EF Core** with code-first migrations; the provider is decided per project. Migrations are committed. Never use `EnsureCreated` outside tests. On a migration conflict (the model snapshot), take main's migrations and snapshot, delete your own migration, and re-run `dotnet ef migrations add`; never hand-merge the snapshot.
- Configuration is `IOptions<T>` bound from appsettings or the environment. Secrets live in **Azure Key Vault** and are read through managed identity. Locally they come from `dotnet user-secrets`. Never commit secrets.
- Logging uses `ILogger<T>` with structured logs, exported to Application Insights through OpenTelemetry.
- Health checks are at `/health/live` and `/health/ready`. `GET /health/version` returns `{ "version": "<v>" }` from the assembly's `InformationalVersion`, which CI stamps (the commit sha on dev, the release tag on prod). Deploy smoke checks and `/factory:devops release` use it to confirm what is running. None of the three is in `openapi.yaml`.
- **Tests: xUnit + Moq**, using xUnit `Assert` (add `Shouldly` only if an ADR says so; avoid FluentAssertions v8+, which has a commercial licence):
  - unit tests: one test class per class under test; **mocks are created in the test class constructor** and stored in readonly fields; naming `Method_Scenario_ExpectedResult`; Arrange/Act/Assert
  - integration tests: `WebApplicationFactory<Program>` plus Testcontainers for the real database engine; no in-memory provider for relational behaviour
  - the contract conformance test described above
- Commands (agents use the quiet forms): `dotnet restore -v q`, `dotnet build -warnaserror -v q -clp:ErrorsOnly`, `dotnet format --verify-no-changes -v q`, and the **affected tests** only: `dotnet test --no-build --nologo -v q --logger "console;verbosity=minimal" --filter "<filter>"`, where the filter covers the feature namespaces touched (`FullyQualifiedName~<Feature>`) plus the guard tests that check every operation (`ContractConformanceTests`, `AuthorizationTests`, `BodyBindingTests`). When shared code changes (`Program.cs`, DI, shared types, test fixtures), widen to the test namespaces that use it, not to the whole suite.
- **CI is the full-suite gate.** Agents never run the unfiltered `dotnet test`: CI runs it (with `--collect:"XPlat Code Coverage"`) on a self-hosted runner on the same machine, and extra local full runs make CI time out. Agents report `full suite: left to CI`, and QA reads CI's result, telling real assertion failures apart from load failures (timeouts, timing tests, the job limit).

## Frontend (`web` repo)

- **React 19 + TypeScript (strict) + Vite**. Package manager is npm (lockfile committed). Node is the current LTS.
- Routing uses React Router. Server state uses TanStack Query wrapping the `openapi-fetch` client. Local state stays in React state or context; add a store only via an ADR.
- Styling: the design tokens from UI-SPEC become CSS custom properties in `src/styles/tokens.css`. The component approach (CSS Modules by default) is decided in the UI spec. `tokens.css` is edited only by `T-00-web` and design-change tasks; feature tasks use existing tokens and report a missing one instead of adding it.
- **Features self-register.** Each feature exports its routes from `src/features/<feature>/routes.tsx` and its MSW handlers from `src/features/<feature>/mocks.ts`. `src/app/router.tsx` and `src/mocks/handlers.ts` collect them with `import.meta.glob(..., { eager: true })`, so a feature task never edits a central routes or handlers list.
- Forms use React Hook Form with Zod schemas.
- Layout:
  ```
  src/api/        schema.d.ts (generated, gitignored), client.ts, queries/
  src/app/        router.tsx (globs features/*/routes.tsx), providers
  src/components/ shared UI components (+ *.test.tsx)
  src/features/<feature>/  routes.tsx, mocks.ts, screens, hooks, components (+ tests)
  src/mocks/      handlers.ts (globs features/*/mocks.ts), browser/server setup
  e2e/            Playwright specs
  ```
- **Tests:** Vitest with React Testing Library and `@testing-library/user-event` for components; MSW for network; **Playwright** for end-to-end, including an `@axe-core/playwright` accessibility check per screen.
- **Mocks in the dev server (for the factory's visual check):** `npm run dev` starts MSW in the browser when `VITE_API_MOCKS=1`, and in that case `src/mocks/browser.ts` exposes `window.__msw = { worker, http, HttpResponse, delay }` (dev builds only, never in production), so an agent can switch a screen to its empty, loading or error state. `gate screens serve` sets the variable.
- **Smoke specs:** `e2e/smoke.spec.ts`, with tests tagged `@smoke`, runs against any deployed URL. `playwright.config.ts` uses `process.env.BASE_URL` when it is set, and starts the preview server with MSW only when it isn't. Smoke tests are **read-only**: they load the key screens, check there are no console errors, and wait for a successful real API response, but never submit forms or create data. CI runs them after every dev and prod deploy.
- **The only allowed e2e skip** is `test.skip(!!process.env.BASE_URL, '<reason>')` for a mock-only test (or `test.skip(!process.env.BASE_URL, '<reason>')` for a live-only one); any other skip makes the merge the human's.
- **Version:** CI writes `dist/version.json` (`{ "version": "<sha or tag>" }`) after the build, served at `/version.json`.
- Commands (agents use the quiet forms): `npm ci --no-audit --no-fund --loglevel=error`, `npm run lint -- --quiet` (ESLint), `npm run typecheck` (`tsc --noEmit`), `npm run i18n:check`, `npm run build --silent`, and the **affected tests** only: `npx vitest related --run --maxWorkers=3 --reporter=dot <changed source files>` plus `npx vitest run --maxWorkers=3 --reporter=dot <changed test files>`, and `npx playwright test <changed spec files> --reporter=line`. When shared code changes (test setup, `src/mocks/**`, `src/app/**`, `src/components/`), widen to the folders that import it, not to the whole suite. Always keep `--maxWorkers=3`.
- **CI is the full-suite gate.** Agents never run the full `npm test` or the full `npx playwright test`; CI runs both. Agents report `full suite: left to CI`.

## Verify: the affected tests (developers and QA run exactly this; CI is the full-suite gate)

Never run the full suite locally: CI runs it on the same machine, and extra full runs make CI time out. Take the changed files from `git diff --name-only --diff-filter=d $(git merge-base origin/main HEAD)` (QA: `gh pr diff <n> --repo <repo> --name-only`). Run everything quietly and read failures only (`| tail -n 60` or `grep -A 20` on the error).

**api**
- `dotnet build -warnaserror -v q -clp:ErrorsOnly`
- `dotnet format --verify-no-changes -v q`
- `dotnet test --no-build --nologo -v q --logger "console;verbosity=minimal" --filter "<filter>"`, where the filter is `FullyQualifiedName~<Feature namespace>` for every feature namespace touched (unit and integration tests), joined with `|`, plus the guard tests that check every operation: `FullyQualifiedName~ContractConformanceTests|FullyQualifiedName~AuthorizationTests|FullyQualifiedName~BodyBindingTests` (or this repo's names; `CODEMAP.md` lists them)
- QA also: `dotnet list package --vulnerable`
- **Shared code changed?** (`Program.cs`, DI modules, shared Domain/Infrastructure types, the `WebApplicationFactory` fixture or other test setup.) Widen the filter to the test namespaces that use it (`grep -rl "<TypeName>" tests/ | xargs -n1 dirname | sort -u`), **not** to the whole suite. If practically every test uses it, keep the features plus the guard tests and write `shared code changed: <file>; wider run left to CI` in the PR.
- While working: `dotnet test --filter "FullyQualifiedName~<Feature>"`.

**web**
- `npm ci --no-audit --no-fund --loglevel=error`, `npm run lint -- --quiet`, `npm run typecheck` (its `pre` script regenerates the API types), `npm run i18n:check`
- `npx vitest related --run --maxWorkers=3 --reporter=dot <changed source files>` and `npx vitest run --maxWorkers=3 --reporter=dot <changed test files>`
- `npm run build --silent`
- `npx playwright test <spec files touched> --reporter=line` (where the environment allows)
- QA also: `npm audit --omit=dev --audit-level=high`
- **Shared code changed?** (test setup or `vitest.config`, the MSW store or `src/mocks/**`, `src/app/**`, shared components in `src/components/`.) Widen to the folders that import it (`grep -rl "<module path>" src | xargs -n1 dirname | sort -u`) with `npx vitest run --maxWorkers=3 --reporter=dot <folders>`, **not** the whole suite. If practically every test uses it, run the feature folders plus `src/components` and `src/mocks`, and write `shared code changed: <file>; wider run left to CI` in the PR.
- Never `npm test` without files; always `--maxWorkers=3`. While working: `npx vitest run --maxWorkers=3 <path>` (or `-t <name>`).

## Azure and delivery

- **Web:** Azure Static Web Apps, with a PR preview environment for every pull request.
- **API:** Azure App Service (Linux) or Azure Container Apps, chosen in an ADR. The default is App Service for a single API and Container Apps when there are multiple services or background workers.
- **IaC: Bicep** in each code repo's `infra/`. Environments are `dev` and `prod`, with `staging` optional.
- **CI/CD: GitHub Actions.** Azure login uses **OIDC federated credentials** (`azure/login`), with no stored secrets. The CI templates are `${CLAUDE_PLUGIN_ROOT}/templates/ci/`.
- Production deploys: `/factory:devops release` publishes **one product version** (`vX.Y.Z`, the same in both repos), api first. Each release triggers that repo's `deploy-prod` job, which waits for the human's approval on the GitHub `prod` environment, deploys, and then runs its smoke check in the same job. The web release starts only after the API is verified in prod. A repo with no changes since the last release is tagged but not redeployed. Environment variables `API_URL` and `WEB_URL` (per environment) point the smoke checks at the right URLs. The operations design lives in `OPERATIONS.md`, next to ARCHITECTURE.md.
- **Hotfixes:** `/factory:hotfix` cuts `hotfix/vX.Y.Z` from the release tag prod runs, and fixes go there through PRs only (a ruleset on `hotfix/**`). CI runs `build-test` on pushes to `hotfix/**`; it never deploys from them to dev. The patch release is published from the hotfix branch (`gh release create --target hotfix/vX.Y.Z`), and the fix is then cherry-picked back to `main` in its own PR.
- Required PR checks: build, format or lint, typecheck, tests, and the contract test (api). Branch protection on `main` requires PRs, 1 review and these checks, with **"require branches to be up to date" off** (or a merge queue, where available), so a PR that is merely behind `main` never needs a rebase.
- **Conflict-free repo hygiene:** a code-repo `.gitattributes` with `CODEMAP.md merge=union` (rows are one per feature, alphabetical), `package-lock.json` and `*ModelSnapshot.cs` marked `-diff` for review, and `src/api/schema.d.ts` in `.gitignore`.
- Observability: Application Insights for both; the SPA uses the JS SDK and the connection string from config.

## Decided per project (ADR required)

Database (Azure SQL, Azure Database for PostgreSQL, Cosmos DB…) · API hosting (App Service vs Container Apps) · auth (Microsoft Entra ID for workforce, Entra External ID for customers, or other) · minimal APIs vs controllers · background processing (hosted service, Azure Functions, Service Bus) · file storage · caching · component styling approach.
