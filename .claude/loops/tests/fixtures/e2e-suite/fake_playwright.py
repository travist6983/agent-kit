#!/usr/bin/env python3
"""A stand-in for `npx playwright test` in the offline tests: writes a Playwright-shaped JSON report.
--list: every test of report.json. A run: S-2 passes when the spec no longer clicks #buy-now."""
import json, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
out = os.environ["PLAYWRIGHT_JSON_OUTPUT_NAME"]
base = json.loads((HERE / "report.json").read_text())
if "--list" in sys.argv:
    Path(out).write_text(json.dumps(base)); sys.exit(0)
spec_src = Path("tests/shop/browse.spec.ts").read_text()
ok = "#buy-now" not in spec_src
spec = base["suites"][0]["suites"][0]["specs"][1]
res = spec["tests"][0]["results"][0]
res["status"] = "passed" if ok else "failed"
if ok:
    res.pop("error", None); res["attachments"] = []
spec["tests"][0]["status"] = "expected" if ok else "unexpected"
base["suites"] = [{"title": "shop/browse.spec.ts", "file": "shop/browse.spec.ts", "specs": [],
                   "suites": [{"title": "S-1 browse", "file": "shop/browse.spec.ts", "specs": [spec]}]}]
Path(out).write_text(json.dumps(base)); sys.exit(0 if ok else 1)
