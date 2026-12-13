## Self-grill before you show the draft (printed by the gate)

Before you show the user your draft, question it yourself. Fix what you can. What needs the human's decision goes in the document's **Concerns for the approver** section: at most 5, most important first, each with what you assumed, why it matters, and the decision you suggest. Write "None." when there are none.

- **Contradictions:** do any two parts disagree (stories, criteria, sections, screens, tasks, test rows)?
- **Testability:** could QA check every acceptance criterion or requirement without guessing?
- **Missing states:** errors, empty data, permissions, concurrent edits, slow or offline, first use.
- **Unstated assumptions:** anything you filled in that neither the user nor the upstream docs said.
- **What could break:** existing behaviour, data, the contract or open tasks this affects, and the riskiest part.
- **Rejected options:** where you chose between options, is the reason written down?

Never invent an answer to make a concern go away: an open concern is better than a made-up decision. In the hand-off, show the concerns to the user first, before the summary.
