# Test plan: <Product name>

## 1. Strategy
| Level | Repo | Scope | Tool | Runs in |
| --- | --- | --- | --- | --- |
| Unit | api | domain + handlers | xUnit + Moq | PR CI |
| Integration + contract | api | endpoints vs `openapi.yaml`, real DB | WebApplicationFactory + Testcontainers | PR CI |
| Component | web | UI states in UI-SPEC | Vitest + RTL + MSW | PR CI |
| End-to-end + a11y | web | key journeys from PRD §6 | Playwright + axe | PR (mocked), dev env (live) |

**Test data:**
**Environments:**

## 2. Traceability matrix
| Story · AC | Test case | Level | Repo | Task | Automated |
| --- | --- | --- | --- | --- | --- |
| S-01 · AC1 | TC-001 <name> | Integration | api | owner/x-api#3 | yes |

## 3. Non-functional checks
| NFR | Check | Pass threshold |
| --- | --- | --- |
| Performance | | |
| Accessibility | axe + keyboard pass | 0 serious violations |
| Security | dependency audit, authz tests | 0 high |

## 4. Manual checks
Only what can't be automated (real devices, screen readers, the product owner's review of text or artwork). The product owner runs them and times them with `/factory:qa manual`.

| ID | Check | Pass when | Your hours |
| --- | --- | --- | --- |
| MAN-01 | | | 0.5 |

## 5. Ambiguous or untestable criteria
- <AC>: <why> → proposed rewording (send to the PO)

## 6. Exit criteria for a release
- All Must ACs pass; no open ❌ in QA reviews; NFR thresholds met; every manual check passed.

## 7. Concerns for the approver
<At most 5, most important first: what was assumed or could not be settled, why it matters, and the decision suggested. Write "None." if there are none. `/factory:approve` and the phone hand-off list these.>
- **<assumption or risk>**: <why it matters>. *Suggested:* <decision>.
