#!/usr/bin/env python3
"""Assemble the onboarding loop's map from the survey, the checked cards and the architect's lens.

The map (contracts/dev-onboard-map.json) is what the quiz's examiner answers from and what the
brain write-back promotes from, so its assembly is deterministic: the model's judgment arrives as
data (cards, and one architect.json), and this script merges it the same way every time.

  * areas come from survey.json, renamed, merged and described by architect.json; a claim in a
    merged area is <new>.<survey id>-<suffix> (core.members-h1), so its origin is in its id
  * claims are the union of every card's claims plus the architect's own (owner and rule claims
    that span areas); a card in `correct` mode removes the claims it lists in drops[]
  * with --prior (a relearn round), the prior map's claims stay unless a newer card replaces
    them: a `fresh` card replaces every claim its own survey area made through its lens (never a
    sibling's in a merged area), any other mode adds and replaces by id. A claim that comes
    through unchanged (same id, text and cites) keeps its verified_round; a changed one starts unverified again, because the quiz has not tested it
  * commands are copied from the survey (the first declared command per purpose), never invented
  * open_questions are the prior map's, every card's gaps and the architect's, each card gap
    tagged with its area
  * two cards of one run that write the same claim id are refused (exit 2), never merged

architect.json (written by the dev-onboard-map agent; every key optional):
  {"summary": "...",
   "areas": {"<survey id>": {"id": "<new id>", "name": "...", "purpose": "..."}},
   "merge": {"<new id>": ["<survey id>", ...]},
   "claims": [ <claims with ids <area>.a<n>, same shape as card claims> ],
   "open_questions": ["..."]}

Usage: assemble_map.py --survey survey.json --cards <dir> --out map.json [--architect architect.json]
                       [--prior map.json] [--md map.md] [--started-at ISO]
Stdout: one JSON line {ok, areas, claims, dropped, kept_verified, out}. Exit 0 ok, 1 contract
violation (nothing written), 2 bad input.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
CONTRACT = os.path.join(ROOT, "contracts", "dev-onboard-map.json")
EMIT = os.path.join(ROOT, "contracts", "emit.py")
NO_COMMIT = "0" * 40  # a tree with no git history: the staleness check treats it as stale everywhere
CLAIM_KEYS = ("id", "area", "kind", "text", "cites", "evidence", "confidence", "source",
              "verified_round")


def load(path):
    with open(path) as fh:
        return json.load(fh)


def area_mapping(survey, arch):
    """old survey id -> new map id, plus the new areas list."""
    rename = {}
    merges = arch.get("merge") or {}
    for new, olds in merges.items():
        for o in olds:
            rename[o] = new
    for old, spec in (arch.get("areas") or {}).items():
        if isinstance(spec, dict) and spec.get("id") and old not in rename:
            rename[old] = spec["id"]
    areas, order = {}, []
    for a in survey.get("areas", []):
        new = rename.get(a["id"], a["id"])
        if new not in areas:
            areas[new] = {"id": new, "name": new.replace("-", " ").title(), "paths": [],
                          "depends_on": set(), "_olds": []}
            order.append(new)
        tgt = areas[new]
        tgt["paths"] += [p for p in a.get("paths", []) if p not in tgt["paths"]]
        tgt["depends_on"] |= {rename.get(d, d) for d in a.get("depends_on", [])}
        tgt["_olds"].append(a["id"])
    for old, spec in (arch.get("areas") or {}).items():
        new = rename.get(old, old)
        if new in areas and isinstance(spec, dict):
            for k in ("name", "purpose"):
                if spec.get(k):
                    areas[new][k] = spec[k]
    out = []
    for aid in order:
        a = areas[aid]
        a["depends_on"] = sorted(a["depends_on"] - {aid})
        a.pop("_olds")
        out.append(a)
    return rename, out


def sources_of(survey, rename):
    """new map id -> the survey ids folded into it, in survey order."""
    src = {}
    for a in survey.get("areas", []):
        src.setdefault(rename.get(a["id"], a["id"]), []).append(a["id"])
    return src


def rehome(claim, rename, sources):
    """Move a claim to its renamed or merged area. The id is a function of the claim alone, so
    it is the same in every round: a plain rename keeps the suffix (members.h1 -> people.h1);
    a merged area always names the survey area a claim came from (members.h1 -> core.members-h1),
    so two cards folded into one area never collide and a relearn can find its own claims."""
    c = {k: claim[k] for k in CLAIM_KEYS if k in claim}
    old = c.get("area")
    new = rename.get(old, old)
    suffix = c["id"].split(".", 1)[1] if "." in c["id"] else c["id"]
    if len(sources.get(new, [])) > 1:
        c["id"] = "%s.%s-%s" % (new, old, suffix)
    elif new != old:
        c["id"] = "%s.%s" % (new, suffix)
    c["area"] = new
    return c


def origin_of(claim_id, area, sources):
    """The survey area a map claim came from (None for an architect claim). Inverse of rehome."""
    suffix = claim_id.split(".", 1)[1] if "." in claim_id else claim_id
    srcs = sources.get(area, [])
    if "-" in suffix:
        head = suffix.rsplit("-", 1)[0]
        if head in srcs:
            return head
    return srcs[0] if len(srcs) == 1 else None


def card_round(path, card):
    """0 for a fresh card; the round a relearn card was written for (<area>.r<n>-<k>.<lens>.json),
    or 1 for a relearn card without one in its name."""
    if card.get("mode", "fresh") == "fresh":
        return 0
    m = re.search(r"\.r(\d+)-\d+\.(?:how|why)\.json$", os.path.basename(path))
    return int(m.group(1)) if m else 1


def lens_of(claim_id):
    """invoices.h3 -> how; core.invoices-w2 (merged) -> why; invoices.a1 -> architect."""
    suffix = claim_id.rsplit(".", 1)[-1].rsplit("-", 1)[-1]
    return {"h": "how", "w": "why", "a": "architect"}.get(suffix[:1], "other")


def same(a, b):
    return all(a.get(k) == b.get(k) for k in ("text", "cites", "kind", "area"))


def assemble(a):
    survey = load(a.survey)
    arch = load(a.architect) if a.architect else {}
    prior = load(a.prior) if a.prior else None
    rename, areas = area_mapping(survey, arch)
    sources = sources_of(survey, rename)
    area_ids = {x["id"] for x in areas}

    cards, card_paths = [], []
    loaded = [(p, load(p)) for p in glob.glob(os.path.join(a.cards, "*.how.json")) +
              glob.glob(os.path.join(a.cards, "*.why.json"))]
    # a relearn card corrects what came before it, so it must apply after every fresh card and
    # after earlier rounds' relearns. Filename order is not that order: cards/cm-sync.r2-00.how.json
    # sorts before cards/cmpayments.how.json, and the fresh card would re-add what the relearn dropped.
    for p, card in sorted(loaded, key=lambda pc: (card_round(pc[0], pc[1]), os.path.basename(pc[0]))):
        cards.append(card)
        card_paths.append(os.path.basename(p))
    survey_ids = {x["id"] for x in survey.get("areas", [])}

    claims = {}  # id -> claim, insertion-ordered
    prior_by_id = {}
    if prior:
        for c in prior.get("claims", []):
            prior_by_id[c["id"]] = c
            claims[c["id"]] = dict(c)

    dropped = set()
    gaps = []
    written_by = {}  # claim id -> the card in this run that wrote it
    for card, card_path in zip(cards, card_paths):
        lens, mode = card.get("lens"), card.get("mode", "fresh")
        src = card.get("area")
        area = rename.get(src, src)
        if mode == "fresh":
            # a fresh card replaces what its own survey area said through its lens, never what a
            # sibling folded into the same merged area said
            for cid in [k for k, c in claims.items()
                        if c.get("area") == area and lens_of(k) == lens
                        and origin_of(k, area, sources) == src]:
                claims.pop(cid)
        for d in card.get("drops") or []:
            did = d.get("id")
            if did not in claims and did:
                did = rehome({"id": did, "area": did.split(".", 1)[0]}, rename, sources)["id"]
            if did in claims:
                claims.pop(did)
                dropped.add(did)
        for c in card.get("claims") or []:
            if src not in survey_ids and src in area_ids:
                # a relearn card written against a map area (a merged or renamed one): its ids
                # are map ids already
                nc = {k: c[k] for k in CLAIM_KEYS if k in c}
            else:
                nc = rehome(c, rename, sources)
            if nc["id"] in written_by:
                # two cards of one run wrote the same id: the later one would silently replace the
                # earlier. Refuse, so the readers' id blocks get fixed instead.
                raise ValueError("claim %s is written by two cards: %s and %s"
                                 % (nc["id"], written_by[nc["id"]], card_path))
            written_by[nc["id"]] = card_path
            claims[nc["id"]] = nc
        for g in card.get("gaps") or []:
            gaps.append("[%s] %s" % (area, g))
    for c in arch.get("claims") or []:
        if c.get("id") in dropped:
            continue  # a relearn card found the code contradicts it; the lens may not re-add it
        # the lens writes in map ids already (<area>.a<n>); only a survey id it used is renamed
        if c.get("area") in area_ids:
            nc = {k: c[k] for k in CLAIM_KEYS if k in c}
        else:
            nc = rehome(c, rename, sources)
        claims[nc["id"]] = nc

    kept = 0
    for cid, c in claims.items():
        pc = prior_by_id.get(cid)
        if pc is not None and same(c, pc) and pc.get("verified_round"):
            c["verified_round"] = pc["verified_round"]
            kept += 1
        else:
            c["verified_round"] = None

    commands = {}
    for cmd in survey.get("commands", []):
        p = cmd.get("purpose")
        if p and p != "other" and p not in commands and cmd.get("source") == "declared":
            commands[p] = cmd["run"]
    for cmd in survey.get("commands", []):
        p = cmd.get("purpose")
        if p and p != "other" and p not in commands:
            commands[p] = cmd["run"]

    open_q = []
    # a relearn round adds to what is still unknown; it never forgets the earlier rounds' questions
    for q in list((prior or {}).get("open_questions") or []) + gaps + list(arch.get("open_questions") or []):
        if q not in open_q:
            open_q.append(q)

    unknown = sorted({c["area"] for c in claims.values() if c.get("area") not in area_ids})
    if unknown:
        raise ValueError("claims for areas the survey does not have: %s" % ", ".join(unknown))
    summary = arch.get("summary") or next(
        (c.get("summary") for c in cards if c.get("lens") == "how" and c.get("summary")), "")
    return {
        "project": survey.get("project"),
        "commit": survey.get("commit") or NO_COMMIT,
        "summary": summary,
        "areas": areas,
        "claims": list(claims.values()),
        "commands": commands,
        "open_questions": open_q,
    }, {"dropped": len(dropped), "kept_verified": kept}


def render_md(m):
    """A plain reading of the map for a person; dev-onboard-teach starts here."""
    out = ["# %s" % m["project"], "", m.get("summary") or "_(no summary yet)_", ""]
    if m.get("commands"):
        out += ["## Commands", ""] + ["- **%s:** `%s`" % kv for kv in sorted(m["commands"].items())] + [""]
    out += ["## Areas", ""]
    for ar in m["areas"]:
        purpose = (": " + ar["purpose"]) if ar.get("purpose") else ""
        out.append("- **%s** (`%s`)%s" % (ar.get("name", ar["id"]), ", ".join(ar["paths"]), purpose))
    out.append("")
    for ar in m["areas"]:
        cs = [c for c in m["claims"] if c["area"] == ar["id"]]
        if not cs:
            continue
        out += ["## %s" % ar.get("name", ar["id"]), ""]
        for c in cs:
            cites = "; ".join(
                ("%s:%s-%s" % (x["path"], x.get("line_start"), x.get("line_end"))) if x.get("path")
                else x.get("ref", "") for x in c.get("cites", []))
            hedge = "" if c.get("source") != "inference" else " (inference, %s)" % c.get("confidence")
            out.append("- `%s` %s: %s%s%s" % (c["id"], c["kind"], c["text"], hedge,
                                               (" [%s]" % cites) if cites else ""))
        out.append("")
    if m.get("open_questions"):
        out += ["## Open questions", ""] + ["- %s" % q for q in m["open_questions"]] + [""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="assemble the onboarding loop's map")
    ap.add_argument("--survey", required=True)
    ap.add_argument("--cards", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--architect")
    ap.add_argument("--prior")
    ap.add_argument("--md")
    ap.add_argument("--started-at")
    a = ap.parse_args()
    for p in (a.survey, a.architect, a.prior):
        if p and not os.path.isfile(p):
            print(json.dumps({"ok": False, "error": "not found: %s" % p}))
            return 2
    if not os.path.isdir(a.cards):
        print(json.dumps({"ok": False, "error": "cards dir not found"}))
        return 2
    try:
        m, stats = assemble(a)
    except (ValueError, KeyError, TypeError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    cmd = [sys.executable, EMIT, "--contract", CONTRACT, "--out", a.out, "--from-json", "-"]
    if a.started_at:
        cmd += ["--started-at", a.started_at]
    p = subprocess.run(cmd, input=json.dumps(m), text=True, capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(p.stderr or p.stdout)
        return 1
    if a.md:
        with open(a.md, "w") as fh:
            fh.write(render_md(m) + "\n")
    print(json.dumps(dict(ok=True, areas=len(m["areas"]), claims=len(m["claims"]), out=a.out, **stats)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
