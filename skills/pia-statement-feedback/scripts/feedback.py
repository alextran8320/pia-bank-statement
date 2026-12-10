#!/usr/bin/env python3
"""Lesson memory for the PIA Bank Statement assistant (stdlib only, Python 3.8+).

Store: ~/.pia-statement-agent/feedback.jsonl  (append-only; retire = append a tombstone)
  load                      -> active rules, compact, newest first (read at session start)
  add --rule R [--scope S] [--bad B] [--good G] [--user U]
  list [--all]              -> with ids
  retire --id ID [--reason R]
Scopes: global | highlight | excel | pdf | chat | customer:<name>
"""
import argparse
import json
import os
import sys
import time
import uuid

STORE = os.environ.get("PIA_STMT_FEEDBACK_FILE") or os.path.expanduser("~/.pia-statement-agent/feedback.jsonl")


def _read():
    rows = []
    if os.path.exists(STORE):
        with open(STORE, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        rows.append(json.loads(ln))
                    except ValueError:
                        pass
    retired = {r["retire"] for r in rows if "retire" in r}
    return [r for r in rows if "rule" in r], retired


def _append(obj):
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    with open(STORE, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _norm(s):
    return " ".join((s or "").lower().split())


def cmd_load(a):
    rules, retired = _read()
    active = [r for r in rules if r["id"] not in retired]
    if not active:
        print("NO LESSONS YET")
        return
    print(f"{len(active)} LESSONS (hard rules, override defaults):")
    for r in reversed(active):
        print(f"- [{r.get('scope', 'global')}] {r['rule']}")


def cmd_add(a):
    rules, retired = _read()
    for r in rules:
        if r["id"] not in retired and _norm(r["rule"]) == _norm(a.rule) and r.get("scope") == a.scope:
            print(f"DUPLICATE {r['id']} (already saved)")
            return
    obj = {"id": uuid.uuid4().hex[:8], "ts": time.strftime("%Y-%m-%d %H:%M"), "scope": a.scope, "rule": a.rule.strip()}
    for k in ("bad", "good", "user"):
        v = getattr(a, k)
        if v:
            obj[k] = v.strip()[:400]
    _append(obj)
    print(f"SAVED {obj['id']} [{a.scope}] {obj['rule']}")


def cmd_list(a):
    rules, retired = _read()
    for r in rules:
        dead = r["id"] in retired
        if dead and not a.all:
            continue
        print(f"{r['id']} {r['ts']} [{r.get('scope', 'global')}]{' (retired)' if dead else ''} {r['rule']}")


def cmd_retire(a):
    rules, retired = _read()
    if a.id not in {r["id"] for r in rules}:
        sys.exit(f"ERROR: no lesson {a.id}")
    _append({"retire": a.id, "ts": time.strftime("%Y-%m-%d %H:%M"), "reason": a.reason or ""})
    print(f"RETIRED {a.id}")


def main():
    ap = argparse.ArgumentParser(prog="feedback")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("load").set_defaults(fn=cmd_load)
    p = sp.add_parser("add")
    p.add_argument("--rule", required=True)
    p.add_argument("--scope", default="global")
    p.add_argument("--bad")
    p.add_argument("--good")
    p.add_argument("--user")
    p.set_defaults(fn=cmd_add)
    p = sp.add_parser("list")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=cmd_list)
    p = sp.add_parser("retire")
    p.add_argument("--id", required=True)
    p.add_argument("--reason")
    p.set_defaults(fn=cmd_retire)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
