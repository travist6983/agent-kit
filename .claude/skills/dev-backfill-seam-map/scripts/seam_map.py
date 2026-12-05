#!/usr/bin/env python3
"""seam_map: every route, the files it reaches, its git churn and a risk rank. No model.

Routes come from the booted app's own router table (list_routes.cjs), so a nested router or a
route registered in a loop is found the same as a plain one. Reach is the handler's own lines
plus the import closure of the modules the handler names, plus the app-level middleware every
request passes through. A module most routes reach, and all middleware, is marked `shared`: the
gate counts only the shared lines a route's own tests run. Each shared file also gets one owner
route, the riskiest that reaches it, for apps that set shared_mutation to "owner". An edge module
is one the tests fake; it is listed and never mutated.

Risk is a declared sum, used only to order the work:
  method (3 for a route that writes, 0 for GET) + the configured weight of each edge it calls
  + log2(1 + commits touching its files) + log2(1 + lines reached / 50)

Usage:
  seam_map.py --app <app-root> --out <evid>/backfill-<project>/seam-map.json [--shared-share 0.6]
Exit 0 written and contract-valid · 1 the app could not be booted or mapped · 2 bad usage.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", "..", "..", ".."))
EMIT = os.path.join(ROOT, "contracts", "emit.py")
CONTRACT = os.path.join(ROOT, "contracts", "dev-backfill-seam-map.json")


def git(app, *args):
    p = subprocess.run(["git", "-C", app] + list(args), capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else None


def lines(app, rel):
    try:
        with open(os.path.join(app, rel)) as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--shared-share", type=float, default=0.6)
    a = ap.parse_args()
    app = os.path.realpath(a.app)
    try:
        with open(os.path.join(app, "backfill.config.json")) as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "backfill.config.json unreadable: %s" % e}))
        return 2
    p = subprocess.run(["node", os.path.join(HERE, "list_routes.cjs"), app], capture_output=True, text=True, cwd=app)
    try:
        listed = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        listed = {"error": (p.stderr or p.stdout).strip()[-400:] or "list_routes.cjs printed nothing"}
    if "error" in listed:
        print(json.dumps({"ok": False, "error": "the app could not be booted and mapped: %s" % listed["error"]}))
        return 1
    notes = list(listed.get("notes", []))

    churn_cache = {}
    have_git = git(app, "rev-parse", "--git-dir") is not None
    if not have_git:
        notes.append("not a git checkout: churn is 0 for every route, so risk ranks on method, edges and size only")
    elif (git(app, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
        notes.append("shallow clone: churn undercounts")
    elif int((git(app, "rev-list", "--count", "HEAD") or "0").strip() or 0) < 5:
        notes.append("fewer than 5 commits: churn says almost nothing, so risk ranks on method, edges and size")

    def churn(rel):
        if rel not in churn_cache:
            out = git(app, "log", "--oneline", "--follow", "--", rel) if have_git else None
            churn_cache[rel] = len(out.splitlines()) if out else 0
        return churn_cache[rel]

    routes = listed["routes"]
    reached_by = {}
    for r in routes:
        for m in r["modules"]:
            reached_by.setdefault(m, []).append(r)
    n = max(1, len(routes))
    shared = {m for m, rs in reached_by.items() if len(rs) >= 2 and len(rs) / n >= a.shared_share}
    edge_risk = cfg.get("edge_risk") or {}
    edge_modules = cfg.get("edge_modules") or {}
    out_routes = []
    for r in routes:
        rid = re.sub(r"[^a-z0-9]+", "-", (r["method"] + " " + r["path"]).lower()).strip("-")
        h = r["handler"]
        reach = [{"path": h["path"], "kind": "handler", "line_start": h["line_start"], "line_end": h["line_end"],
                  "lines": h["line_end"] - h["line_start"] + 1}]
        reach += [{"path": m, "kind": "shared" if m in shared else "module", "lines": lines(app, m)} for m in r["modules"]]
        reach += [{"path": m["path"], "kind": "shared", "line_start": m["line_start"], "line_end": m["line_end"],
                   "lines": m["line_end"] - m["line_start"] + 1} for m in listed.get("middleware", [])]
        reach += [{"path": edge_modules[e], "kind": "edge", "lines": lines(app, edge_modules[e])} for e in r["edges"]]
        own = sum(x["lines"] for x in reach if x["kind"] in ("handler", "module"))
        ch = sum(churn(x["path"]) for x in reach if x["kind"] in ("handler", "module"))
        f = {"method": 0.0 if r["method"] in ("GET", "HEAD", "OPTIONS") else 3.0,
             "edges": float(sum(edge_risk.get(e, 1) for e in r["edges"])),
             "churn": round(math.log2(1 + ch), 2), "reach": round(math.log2(1 + own / 50.0), 2)}
        out_routes.append({"id": rid, "method": r["method"], "path": r["path"], "handler": h, "reach": reach,
                           "owner_of": [], "churn": ch, "risk": {"score": round(sum(f.values()), 2), "factors": f}})
    ids = [r["id"] for r in out_routes]
    if len(set(ids)) != len(ids):
        print(json.dumps({"ok": False, "error": "two routes share an id: %s" % sorted(i for i in ids if ids.count(i) > 1)}))
        return 1
    out_routes.sort(key=lambda r: (-r["risk"]["score"], r["id"]))
    shared_out = []
    for m in sorted(shared):
        owner = next(r for r in out_routes if any(x["path"] == m for x in r["reach"]))
        owner["owner_of"].append(m)
        shared_out.append({"path": m, "reached_by": len(reached_by[m]), "owner": owner["id"]})
    for m in listed.get("middleware", []):
        if out_routes and m["path"] not in out_routes[0]["owner_of"]:
            out_routes[0]["owner_of"].append(m["path"])
            shared_out.append({"path": m["path"], "reached_by": len(out_routes), "owner": out_routes[0]["id"]})
    doc = {"project": cfg.get("project") or os.path.basename(app),
           "commit": (git(app, "rev-parse", "HEAD") or "").strip(), "app_entry": cfg["app_entry"],
           "routes": out_routes, "shared": shared_out, "notes": notes}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    p = subprocess.run([sys.executable, EMIT, "--contract", CONTRACT, "--out", a.out, "--from-json", "-", "--no-timing"],
                       input=json.dumps(doc), text=True, capture_output=True)
    if p.returncode != 0:
        print(json.dumps({"ok": False, "error": (p.stderr or p.stdout).strip()[-400:]}))
        return 1
    print(json.dumps({"ok": True, "routes": len(out_routes), "shared": len(shared_out), "notes": notes, "out": a.out,
                      "order": [r["id"] for r in out_routes]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
