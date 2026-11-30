#!/usr/bin/env python3
"""Your go-aheads: the questions the factory asks you, answered on the phone (OK / Hold) or in VS Code
(/factory:ok, /factory:hold), whichever comes first. Run through the gate.

The mode decides who gives the OK. In assisted mode the factory asks you before it starts a task and before
it merges a PR; in autonomous mode it gives its own OK (and asks only when a merge rule holds a PR back).
A run never waits for an answer: it records the question, sends it and ends. Your OK starts the next step.

  bash scripts/gate decide list                     the open questions
  bash scripts/gate decide ok [id | ref]            human-only (/factory:ok): start the task or merge the PR
  bash scripts/gate decide hold [id | ref] [why]    human-only (/factory:hold): skip the task or hold the PR

Questions (kept in ~/.factory/decisions-<product>.json, written only by the gate):
  start <task ref>        "Start api#12?"   OK starts a run for that task.
  merge <pr ref> @<sha>   "Merge api#31?"   OK merges it if every merge rule still holds for that exact commit;
                                            if the PR changed since you were asked, it is asked again.
The first answer wins; a second one is refused. Questions expire after 3 days.
"""
from __future__ import annotations

import json
import sys

import gate
import limits
import notify

EXPIRE_H = 72


def path():
    return limits.home() / f"decisions-{limits.product()}.json"


def _expire(d: dict) -> None:
    now = limits.now_dt()
    for it in (d.get("items") or {}).values():
        asked = limits.parse_ts(it.get("asked"))
        if it.get("state") == "open" and asked and (now - asked).total_seconds() > EXPIRE_H * 3600:
            it.update(state="expired", answered=limits.iso(now))


def items(state: str | None = "open", kind: str | None = None) -> list[dict]:
    d = limits.update_json(path(), _expire)
    out = [it for it in (d.get("items") or {}).values()
           if (state is None or it.get("state") == state) and (kind is None or it.get("kind") == kind)]
    return sorted(out, key=lambda it: it.get("asked", ""))


def ask(kind: str, ref: str, text: str, sha: str | None = None, url: str | None = None) -> str:
    """Record a question and send it, unless the same one is already open. Returns a status line."""
    created = {}

    def put(d):
        _expire(d)
        its = d.setdefault("items", {})
        for it in its.values():
            if it.get("state") == "open" and it.get("kind") == kind and it.get("ref") == ref:
                if it.get("sha") == sha:
                    created["existing"] = it["id"]
                    return
                it.update(state="expired", answered=limits.iso(limits.now_dt()))  # the PR changed: ask again
        n = int(d.get("next", 1))
        d["next"] = n + 1
        qid = f"q{n}"
        its[qid] = {"id": qid, "kind": kind, "ref": ref, "sha": sha, "text": text, "state": "open",
                    "asked": limits.iso(limits.now_dt())}
        created["id"] = qid
    limits.update_json(path(), put)
    if "existing" in created:
        return f"DECIDE OPEN: {created['existing']} ({kind} {ref}) is already waiting for you"
    qid = created["id"]
    sent = notify.alert("decide", f"{text}\nOK here, or `/factory:ok {ref}` in VS Code.", task=ref if kind == "start" else None,
                        pr=ref if kind == "merge" else None, url=url, extra={"decision": qid})
    return f"DECIDE ASKED: {qid} {kind} {ref} ({sent})"


def _find(sel: str) -> tuple[dict | None, str]:
    open_ = items()
    sel = (sel or "").strip()
    if not sel:
        if len(open_) == 1:
            return open_[0], ""
        if not open_:
            return None, "nothing is waiting for you"
        return None, "several questions are open; name one: " + ", ".join(f"{it['id']} ({it['kind']} {it['ref']})" for it in open_)
    allits = items(state=None)
    for it in reversed(allits):
        if it["id"] == sel:
            return it, ""
    import timelog
    try:
        want = timelog.norm_task(sel).lower()
    except Exception:
        want = sel.lower()
    for it in reversed(open_):
        try:
            if timelog.norm_task(it["ref"]).lower() == want:
                return it, ""
        except Exception:
            if it["ref"].lower() == want:
                return it, ""
    return None, f"no open question for {sel}"


def answer(sel: str, verdict: str, by: str, why: str = "") -> str:
    it, err = _find(sel)
    if not it:
        return f"DECIDE: {err}."
    claimed = {}

    def take(d):
        cur = (d.get("items") or {}).get(it["id"]) or {}
        if cur.get("state") != "open":
            claimed["was"] = cur
            return
        cur.update(state=verdict, answered=limits.iso(limits.now_dt()), by=by, why=why[:200])
        claimed["ok"] = True
    limits.update_json(path(), take)
    if not claimed.get("ok"):
        was = claimed.get("was") or {}
        return (f"DECIDE: {it['id']} ({it['kind']} {it['ref']}) was already answered: {was.get('state')}"
                + (f" ({was.get('by')})" if was.get("by") else "") + ".")
    notify.emit("decided", f"{'✅' if verdict == 'ok' else '✋'} {it['kind']} {it['ref']}: {verdict} ({by})", task=it["ref"])
    if it["kind"] == "start":
        if verdict == "hold":
            import watch
            watch.skip_today(it["ref"])
            return f"DECIDE: held {it['ref']}: not offered again today."
        import watch
        ok, reason = watch.can_start(by_human=True)
        if not ok:
            return f"DECIDE: OK recorded for {it['ref']}, but it can't start now: {reason}."
        return "DECIDE: " + watch.launch(f"/factory:build {it['ref']}").replace("LAUNCH: ", "started ")
    import merge
    repo, num = it["ref"].rsplit("#", 1)
    if verdict == "hold":
        merge.gh(["pr", "edit", num, "--repo", repo, "--add-label", "hold"])
        return f"DECIDE: held {it['ref']} (label `hold` added)."
    return "DECIDE: " + merge.merge_with_ok(repo, int(num), it.get("sha"), by)


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    sub = args[0].lower() if args else "list"
    try:
        if sub == "list":
            open_ = items()
            if not open_:
                print("DECIDE: nothing is waiting for you.")
            for it in open_:
                print(f"DECIDE OPEN: {it['id']} {it['kind']} {it['ref']}"
                      + (f" @{it['sha'][:7]}" if it.get("sha") else "") + f" (asked {it['asked']}): {it['text'].splitlines()[0]}")
        elif sub in ("ok", "hold"):
            sel = args[1] if len(args) > 1 else ""
            print(answer(sel, sub, "VS Code", " ".join(args[2:])))
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError, OSError, KeyError) as e:
        print(f"DECIDE UNAVAILABLE: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
