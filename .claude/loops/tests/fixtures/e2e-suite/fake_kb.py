#!/usr/bin/env python3
"""A stand-in for the kb CLI: answers flakiness searches from FAKE_KB_FLAKES (json {spec: row}),
logs every call to FAKE_KB_LOG, and says ok to every write. Never touches a database."""
import json, os, sys
args = sys.argv[1:]
if args[:1] == ["--project"]:  # the global flag the callers put before the verb
    args = args[2:]
with open(os.environ.get("FAKE_KB_LOG", "/dev/null"), "a") as fh:
    fh.write(json.dumps(args) + "\n")
if args[:2] == ["search", "flakiness"]:
    flakes = json.loads(os.environ.get("FAKE_KB_FLAKES", "{}"))
    spec = args[args.index("--spec") + 1]
    print(json.dumps({"ok": True, "results": [flakes[spec]] if spec in flakes else []}))
elif args[:1] in (["search"], ["read"]):
    print(json.dumps({"ok": True, "results": [], "rows": []}))
else:
    print(json.dumps({"ok": True, "receipt": {"id": 1}}))
