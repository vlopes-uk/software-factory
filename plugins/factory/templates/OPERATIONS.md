# Operations: <Product name>

Owner: DevOps (`/factory:devops plan`). Approved together with ARCHITECTURE.md.

## 1. Environments
| Env | Purpose | Web (SWA) | API host | Data | Deploys on | Approval |
| --- | --- | --- | --- | --- | --- | --- |
| preview | per-PR check | SWA PR preview | dev API | dev DB | every PR (web) | none |
| dev | integration | | | | push to `main` | none |
| prod | users | | | | GitHub release published | **human (GitHub `prod` environment)** |

## 2. Azure resources
Region: <region> · Naming: `<type>-<product>-<env>` (for example `app-booking-prod`, `kv-booking-prod`)

| Resource | dev | prod | Notes (SKU, settings) |
| --- | --- | --- | --- |
| Resource group | rg-<p>-dev | rg-<p>-prod | |
| Static Web App | | | |
| API host (App Service / Container Apps per ADR) | | | |
| Database (per ADR) | | | backups, geo-redundancy |
| Key Vault | | | RBAC mode, managed identity access |
| Application Insights + Log Analytics | | | retention, sampling |

## 3. Infrastructure as code
| Repo | `infra/` modules | Parameters per env |
| --- | --- | --- |
| api | main.bicep → apiHost, database, keyVault, appInsights | `env`, SKU |
| web | main.bicep → staticWebApp | `env` |

## 4. CI/CD
| Repo | On PR | On push to main | On release published |
| --- | --- | --- | --- |
| api | build, format, test, contract test | deploy dev (OIDC) + smoke (`/health/version`, `/health/ready`) | deploy-prod (waits for approval) + smoke |
| web | lint, typecheck, test, build, e2e; SWA preview | deploy dev + `@smoke` Playwright | deploy-prod (waits for approval) + `/version.json` + `@smoke` |

Releases (`/factory:devops release`): one product version `vX.Y.Z` for both repos. **api first**, verified in prod (smoke, version, error rate), **then web**. A repo with no changes since the last release is tagged but not redeployed. History: `ops/RELEASES.md`.
Environment variables per environment: `API_URL`, `WEB_URL` (used by the smoke checks), plus the Azure IDs and app names.

## 5. Identity and secrets
- GitHub → Azure: OIDC federated credentials per repo and environment; the service principal has Contributor **on its resource group only**.
- App → Azure: managed identity → Key Vault and the database (no connection-string passwords where the service supports Entra auth).
- GitHub secrets: none, except the SWA deployment token if needed.

## 6. Monitoring and alerts
| Signal | Threshold | Action |
| --- | --- | --- |
| Availability test on `/health/ready` (prod) | 2 failures in 5 min | email <owner> |
| API 5xx rate | > 2% over 10 min | email |
| p95 latency (key endpoints from NFRs) | > <ms> | email |
| Budget | 80% / 100% of <ceiling>/month | email |

## 7. Backups, rollback, recovery
- DB: <point-in-time restore window>; restore drill: <frequency>.
- App rollback: re-run the previous release's `deploy-prod` job. A DB migration that isn't backward compatible needs a written rollback plan in its PR.
- Urgent fix that can't wait for the next release: `/factory:hotfix`. It considers a rollback first, then branches `hotfix/vX.Y.Z` from the prod tag, ships only that fix as a patch release, and back-merges it to `main`.

## 8. Cost estimate (per month, estimate)
| Item | dev | prod | Assumption |
| --- | --- | --- | --- |
| | | | |
| **Total** | | | |

## 9. Open questions
- [ ]

## 10. Concerns for the approver
<At most 5, most important first: what was assumed or could not be settled, why it matters, and the decision suggested. Write "None." if there are none. `/factory:approve` and the phone hand-off list these.>
- **<assumption or risk>**: <why it matters>. *Suggested:* <decision>.
