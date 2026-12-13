# EXP-NNN: <Idea>, findings

| Field | Value |
| --- | --- |
| Asked by | <human> |
| Baseline read | PRD / ARCHITECTURE / openapi.yaml / CODEMAPs as of YYYY-MM-DD (or "no architecture yet") |
| Last revised | YYYY-MM-DD |

## 1. The idea
<In the user's words, then restated in 2–3 sentences: what the user wants to be able to do, and why.>

## 2. Verdict on feasibility
**Feasible?** Yes / Yes, with caveats / Unclear until the PoC / No
<2–4 sentences. What makes it possible (or not) in this stack: .NET 10 API, React 19 web, Azure.>

## 3. How it fits the current app
| Area | Impact |
| --- | --- |
| Stories / journeys touched | S-NN … or none |
| Architecture sections | §N … |
| API contract | new operations / changed operations (**BREAKING?**) |
| Data model | new entities, migrations |
| Azure resources / cost | new services, rough monthly cost |
| Screens | SCR-NN … or new screens |

## 4. Approaches
### A. <Name>
- **How:** <a few lines>
- **Effort:** S / M / L (rough developer-days)
- **Cost and running:** <Azure services, licences, monthly estimate>
- **Pros:**
- **Cons and risks:**
- **New dependencies:** <NuGet / npm packages, external services>

### B. <Name>
…

## 5. Comparison
| | A | B | C |
| --- | --- | --- | --- |
| Effort | | | |
| Cost | | | |
| Risk | | | |
| Fits current architecture | | | |
| User experience | | | |

**Recommendation:** <letter and one-line why>

## 6. What the PoC must prove
<The open questions only a running spike can answer, as checkable statements. Keep it to 2–5.>
1. <e.g. "The web app keeps working offline and syncs queued bookings when back online, without duplicates.">

## 7. Sources
- [Title](URL)

## 8. Concerns for the approver
<At most 5, most important first: what was assumed or could not be settled, why it matters, and the decision suggested. Write "None." if there are none. `/factory:approve` and the phone hand-off list these.>
- **<assumption or risk>**: <why it matters>. *Suggested:* <decision>.

---

**Chosen approach:** <A, B or C, plus one line why. Filled in after the human picks.>
