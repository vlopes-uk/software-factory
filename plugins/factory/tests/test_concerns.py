"""Grilling interviews, self-grill and "Concerns for the approver" (SDLC playbook plan, phase 1)."""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from test_gate import PLUGIN, run, write, cr_doc  # also isolates FACTORY_HOME and Telegram

sys.path.insert(0, str(PLUGIN / "scripts"))

PRD = """# PRD
## 9. Open questions
- [ ] none

## 10. Concerns for the approver
<At most 5 ...>
- **Booking slots are 30 min**: the user didn't say. *Suggested:* confirm.
- **No payments in v1**: assumed from scope,
  which matters for the epics. *Suggested:* keep out.
```
- not a concern (inside a fence)
```
"""


def test_concerns_parsing_and_templates():
    import gate
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "PRD.md"
        f.write_text(PRD, encoding="utf-8")
        items = gate.concerns_in(f)
        assert len(items) == 2, items
        assert items[1].endswith("which matters for the epics. *Suggested:* keep out."), items
        f.write_text("# X\n## 3. Concerns for the approver\nNone.\n## 4. Next\n- not this\n", encoding="utf-8")
        assert gate.concerns_in(f) == []
        f.write_text("# X\n## 1. Open questions\n- [ ] q\n", encoding="utf-8")
        assert gate.concerns_in(f) is None                               # no section at all
        assert gate.concerns_in(Path(d) / "missing.md") is None
    for t in ("PRD.md", "change/REQUIREMENTS.md", "ARCHITECTURE.md", "UI-SPEC.md", "PLAN.md", "TEST-PLAN.md",
              "OPERATIONS.md", "explore/FINDINGS.md"):
        assert gate.concerns_in(PLUGIN / "templates" / t) == [], t       # section present, placeholder only
    findings = (PLUGIN / "templates/explore/FINDINGS.md").read_text(encoding="utf-8")
    assert findings.rstrip().splitlines()[-1].startswith("**Chosen approach:**")   # still the last line


def test_concerns_command_alert_and_approve():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        assert run(repo, "concerns", "requirements")[1].startswith("CONCERNS: no document")
        write(repo, "docs/factory/01-requirements/PRD.md", PRD)
        code, out = run(repo, "concerns", "requirements", "--alert")
        assert code == 0 and "CONCERNS requirements: 2 open concern(s)." in out, out
        assert "1. **Booking slots are 30 min**" in out and "NOTIFY" in out, out
        code, out = run(repo, "approve", "requirements")
        assert code == 0 and "Approved with: 2 open concern(s)." in out, out
        assert '"open_concerns": 2' in (Path(repo) / ".factory/state.json").read_text()
        # architecture reads both ARCHITECTURE.md and OPERATIONS.md, and says which document each came from
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "# A\n## 15. Concerns for the approver\n- **a1**: x\n")
        write(repo, "docs/factory/02-architecture/OPERATIONS.md", "# O\n## 9. Open questions\n")
        out = run(repo, "concerns", "architecture")[1]
        assert "1 open concern" in out and "[ARCHITECTURE.md]" in out and "OPERATIONS.md has no" in out, out
        assert run(repo, "concerns", "build")[0] == 2
        # a change request
        assert run(repo, "change", "new", "Waitlist")[0] == 0
        cr_doc(repo, "CR-001-waitlist", "01-requirements", "REQUIREMENTS.md",
               "# R\n## 10. Concerns for the approver\nNone.\n")
        out = run(repo, "concerns", "requirements", "--scope", "CR-001")[1]
        assert "CONCERNS CR-001 requirements: no open concerns." in out, out


def test_context_prints_grilling_and_self_grill():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        out = run(repo, "context", "po", "A booking app")[1]
        assert "Interview: grill the user" in out and "one question at a time" in out
        assert "the whole product" in out and "Self-grill before you show the draft" in out
        assert "concerns requirements --alert" in out                      # the hand-off goes through the gate
        for role in ("architect", "design"):
            assert "Interview: grill the user" in run(repo, "context", role)[1], role
        for role, args in (("plan", []), ("qa", ["plan"]), ("devops", ["plan"])):
            out = run(repo, "context", role, *args)[1]
            assert "Interview: grill" not in out and "Self-grill" in out, role
        assert "Self-grill" not in run(repo, "context", "qa", "pr", "api#3")[1]
        out = run(repo, "context", "po", "review")[1]
        assert "Interview: grill" not in out and "Review mode" in out      # review mode doesn't interview
        # change requests: only the feature; promoted from an exploration: only what it leaves open
        assert run(repo, "change", "new", "Waitlist")[0] == 0
        out = run(repo, "context", "po", "CR-001")[1]
        assert "only this feature" in out and "concerns requirements --scope CR-001 --alert" in out, out
        sp = Path(repo) / ".factory/state.json"
        st = json.loads(sp.read_text())
        st["changes"]["CR-001"]["exploration"] = "EXP-004"
        sp.write_text(json.dumps(st))
        out = run(repo, "context", "po", "CR-001")[1]
        assert "only what EXP-004's FINDINGS.md and POC-REPORT.md leave open" in out, out


def test_explore_discuss_prints_grilling():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        out = run(repo, "explore", "new", "Offline mode")[1]
        assert "CREATED EXP-001" in out and "Interview: grill the user" in out and "Self-grill" in out
        assert "Interview: grill" in run(repo, "explore", "pre", "EXP-001")[1]
        assert "Interview: grill" in run(repo, "explore", "pre", "EXP-001 what about sync?")[1]
        assert "Interview: grill" not in run(repo, "explore", "pre", "EXP-001 poc")[1]
        assert "Interview: grill" not in run(repo, "explore", "pre", "list")[1]
        f = "docs/factory/explorations/EXP-001-offline-mode/FINDINGS.md"
        write(repo, f, "# F\n## 8. Concerns for the approver\n- **sync conflicts**: y\n\n---\n\n"
                       "**Chosen approach:** B, service worker\n")
        out = run(repo, "concerns", "EXP-001")[1]
        assert "CONCERNS EXP-001 approach: 1 open concern(s)." in out, out
        code, out = run(repo, "approve", "EXP-001", "approach")
        assert code == 0 and "Approved with: 1 open concern(s)." in out, out


if __name__ == "__main__":
    test_concerns_parsing_and_templates()
    test_concerns_command_alert_and_approve()
    test_context_prints_grilling_and_self_grill()
    test_explore_discuss_prints_grilling()
    print("all tests passed")
