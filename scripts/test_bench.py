#!/usr/bin/env python3
"""Offline tests for scripts/bench: log discovery, usage dedupe, cost math, and the CSV round trip.

    python3 scripts/test_bench.py
"""
import csv
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
BENCH = KIT / "scripts" / "bench"
_loader = importlib.machinery.SourceFileLoader("bench", str(BENCH))
_spec = importlib.util.spec_from_loader("bench", _loader)
bench = importlib.util.module_from_spec(_spec)
_loader.exec_module(bench)
PRICES = json.loads((KIT / "bench" / "prices.json").read_text())


def ts(dt):
    return dt.isoformat().replace("+00:00", "Z")


def user(sid, cwd, at, text, **kw):
    return {"type": "user", "sessionId": sid, "cwd": str(cwd), "timestamp": ts(at),
            "message": {"role": "user", "content": text}, **kw}


def assistant(sid, cwd, at, mid, model="claude-opus-5-5", **usage):
    u = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
         "cache_creation_input_tokens": 0, **usage}
    return {"type": "assistant", "sessionId": sid, "cwd": str(cwd), "timestamp": ts(at),
            "message": {"id": mid, "model": model, "usage": u}}


def read_csv(path: Path):
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def write_jsonl(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class Discovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name) / "claude-client"
        self.kit = Path(self.tmp.name) / "agent-kit"
        self.repo = Path(self.tmp.name) / "crm"
        self.wt = Path(self.tmp.name) / "crm-wt-1"
        self.t0 = datetime.now(timezone.utc) - timedelta(minutes=30)
        self.t1 = self.t0 + timedelta(minutes=20)

    def tearDown(self):
        self.tmp.cleanup()

    def proj(self, root):
        return self.cfg / "projects" / bench.encode_project_dir(root)

    def test_folder_name_matches_claude_code(self):
        self.assertEqual(bench.encode_project_dir(Path("/Users/t/dev/agent-kit")), "-Users-t-dev-agent-kit")
        self.assertEqual(bench.encode_project_dir(Path("/home/t/my.repo_x")), "-home-t-my-repo-x")

    def test_finds_kit_session_subagents_and_worktree_but_not_others(self):
        t = self.t0 + timedelta(minutes=1)
        # the `agent-kit run` session: filed under the KIT's folder, not the repo's
        write_jsonl(self.proj(self.kit) / "s-main.jsonl", [
            user("s-main", self.kit, t, "Run the defect loop for PROJ-1"),
            assistant("s-main", self.kit, t, "m1", input_tokens=10, output_tokens=5),
            # the same message streamed as a second content block: counted once
            assistant("s-main", self.kit, t, "m1", input_tokens=10, output_tokens=7),
            user("s-main", self.kit, t + timedelta(minutes=3), "yes, go on"),
        ])
        # an agent it spawned, in the session's subagents folder, working in a worktree
        write_jsonl(self.proj(self.kit) / "s-main" / "subagents" / "agent-a1.jsonl", [
            assistant("s-main", self.wt, t + timedelta(minutes=2), "m2", model="claude-sonnet-5-5",
                      input_tokens=100, cache_read_input_tokens=1000, isSidechain=True),
        ])
        # a separate claude process started in a worktree of the repo
        write_jsonl(self.proj(self.wt) / "s-wt.jsonl", [
            user("s-wt", self.wt, t + timedelta(minutes=4), "verify PROJ-1"),
            assistant("s-wt", self.wt, t + timedelta(minutes=4), "m3", output_tokens=50),
        ])
        # noise: another project in the window, and a kit session from before the run
        write_jsonl(self.cfg / "projects" / "-home-t-other" / "s-other.jsonl", [
            assistant("s-other", "/home/t/other", t, "m9", output_tokens=999),
        ])
        write_jsonl(self.proj(self.kit) / "s-old.jsonl", [
            assistant("s-old", self.kit, self.t0 - timedelta(hours=2), "m8", output_tokens=999),
        ])
        found = bench.collect([self.cfg], [self.kit, self.repo, self.wt], self.t0, self.t1)
        self.assertEqual(set(found["sessions"]), {"s-main", "s-wt"})
        self.assertEqual(set(found["messages"]), {"m1", "m2", "m3"})
        self.assertEqual(found["messages"]["m1"]["usage"]["output_tokens"], 7)
        self.assertEqual(found["human_touches"], 1)
        s = bench.summarize(found, PRICES)
        self.assertEqual(s["tokens"], {"input": 110, "output": 57, "cw": 0, "cr": 1000})
        self.assertEqual(s["models"], {"claude-opus-5-5": 2, "claude-sonnet-5-5": 1})

    def test_pinned_sessions_only(self):
        t = self.t0 + timedelta(minutes=1)
        for sid in ("a", "b"):
            write_jsonl(self.proj(self.kit) / f"{sid}.jsonl", [
                assistant(sid, self.kit, t, f"m-{sid}", output_tokens=1)])
        found = bench.collect([self.cfg], [self.kit], self.t0, self.t1, pinned={"b"})
        self.assertEqual(set(found["sessions"]), {"b"})
        self.assertEqual(set(found["messages"]), {"m-b"})

    def test_resumed_session_keeps_only_this_runs_turns(self):
        write_jsonl(self.proj(self.kit) / "r.jsonl", [
            assistant("r", self.kit, self.t0 - timedelta(days=1), "old", output_tokens=500),
            assistant("r", self.kit, self.t0 + timedelta(minutes=2), "new", output_tokens=5),
        ])
        found = bench.collect([self.cfg], [self.kit], self.t0, self.t1)
        self.assertEqual(set(found["messages"]), {"new"})


class Cost(unittest.TestCase):
    def cost(self, model, **usage):
        found = {"messages": {"x": {"model": model, "usage": usage}}}
        return bench.summarize(found, PRICES)

    def test_opus_with_1h_cache_split(self):
        s = self.cost("claude-opus-5-5", input_tokens=1_000_000, output_tokens=1_000_000,
                      cache_read_input_tokens=1_000_000, cache_creation_input_tokens=2_000_000,
                      cache_creation={"ephemeral_5m_input_tokens": 1_000_000, "ephemeral_1h_input_tokens": 1_000_000})
        self.assertAlmostEqual(s["cost"], 4 + 20 + 0.2 + 5 + 8)

    def test_dated_model_id_and_fast_mode(self):
        s = self.cost("claude-opus-5-5-20261101", output_tokens=1_000_000, speed="fast")
        self.assertAlmostEqual(s["cost"], 40.0)

    def test_haiku_long_prompt_card(self):
        short = self.cost("claude-haiku-5-5", input_tokens=50_000)
        long = self.cost("claude-haiku-5-5", input_tokens=200_000)
        self.assertAlmostEqual(short["cost"], 0.005)
        self.assertAlmostEqual(long["cost"], 0.1)

    def test_unknown_model_is_flagged_not_guessed(self):
        s = self.cost("some-new-model", input_tokens=1_000_000)
        self.assertEqual(s["cost"], 0)
        self.assertEqual(s["unknown"], ["some-new-model"])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.out, self.cfg, self.repo = root / "out", root / "cfg", root / "crm"
        (self.cfg / "projects").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        g = ["git", "-C", str(self.repo), "-c", "user.email=t@example.com", "-c", "user.name=t"]
        (self.repo / "a.txt").write_text("one\n")
        subprocess.run(g + ["add", "."], check=True)
        subprocess.run(g + ["commit", "-qm", "one"], check=True)
        self.first = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                    capture_output=True, text=True).stdout.strip()
        (self.repo / "a.txt").write_text("two\n")
        subprocess.run(g + ["commit", "-qam", "two"], check=True)
        self.out.mkdir()
        (self.out / "p.md").write_text("Fix PROJ-1\n")
        (self.out / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": "1", "key": "PROJ-1", "start_commit": self.first, "prompt_file": "p.md"}]}))
        self.env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.cfg), "HOME": str(root)}
        self.env.pop("AGENT_KIT_BENCH_DIR", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_bench(self, *args):
        return subprocess.run([sys.executable, str(BENCH), "--out", str(self.out), *args],
                              capture_output=True, text=True, env=self.env)

    def test_refuses_repo_not_marked_as_bench_clone(self):
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not marked as a bench clone", r.stderr)

    def test_refuses_dirty_repo(self):
        (self.repo / ".git" / bench.BENCH_MARK).touch()
        (self.repo / "a.txt").write_text("dirty\n")
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch")
        self.assertIn("local changes", r.stderr)

    def test_start_finish_score_round_trip(self):
        (self.repo / ".git" / bench.BENCH_MARK).touch()
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch",
                           "--effort", "medium")
        self.assertEqual(r.returncode, 0, r.stderr)
        head = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, self.first)
        run_id = next((self.out / "runs").iterdir()).name
        t = datetime.now(timezone.utc)
        write_jsonl(self.cfg / "projects" / bench.encode_project_dir(self.repo.resolve()) / "s1.jsonl", [
            user("s1", self.repo.resolve(), t, "Fix PROJ-1"),
            assistant("s1", self.repo.resolve(), t, "m1", input_tokens=1_000_000, output_tokens=100_000),
        ])
        r = self.run_bench("finish", run_id)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_bench("score", run_id, "7", "--notes", "missed the cross store test")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = read_csv(self.out / "results.csv")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(list(row), bench.COLUMNS)
        self.assertEqual((row["task"], row["variant"], row["score"], row["hard_fail"]), ("1", "B", "7", "0"))
        self.assertEqual(row["cost_usd_est"], "6.0000")
        self.assertEqual(row["sessions"], "1")
        self.assertEqual(row["effort"], "medium")
        self.assertIn("missed the cross store test", row["notes"])
        # finishing again (for example with --session) keeps the score
        r = self.run_bench("finish", run_id, "--session", "s1")
        self.assertEqual(r.returncode, 0, r.stderr)
        row = read_csv(self.out / "results.csv")[0]
        self.assertEqual(row["score"], "7")
        usage = json.loads((self.out / "runs" / run_id / "usage.json").read_text())
        self.assertEqual(usage["config_dirs"], [str(self.cfg.resolve())])

    def test_fixtures_and_bench_branches(self):
        (self.repo / ".git" / bench.BENCH_MARK).touch()
        tickets = Path(self.tmp.name) / "tickets"
        tickets.mkdir()
        (tickets / "PROJ-1.json").write_text("{}")          # left by an earlier run
        (tickets / "PROJ-1.comments.md").write_text("old")
        (self.out / "PROJ-1.md").write_text("# Frozen ticket\nbody\n")
        tasks = json.loads((self.out / "tasks.json").read_text())
        tasks["paths"] = {"tickets": str(tickets)}
        tasks["tasks"][0]["fixtures"] = [{"from": "PROJ-1.md", "to": "{tickets}/PROJ-1.md",
                                          "clear": ["PROJ-1.json", "PROJ-1.comments.md"]}]
        tasks["tasks"][0]["branches"] = {"bench/base": self.first}
        (self.out / "tasks.json").write_text(json.dumps(tasks))
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(p.name for p in tickets.iterdir()), ["PROJ-1.md"])
        sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "bench/base"],
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(sha, self.first)
        tasks["tasks"][0]["branches"] = {"main": self.first}
        (self.out / "tasks.json").write_text(json.dumps(tasks))
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch")
        self.assertIn("must start with bench/", r.stderr)

    def test_hard_fail_scores_zero(self):
        (self.repo / ".git" / bench.BENCH_MARK).touch()
        self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo), "--no-launch")
        run_id = next((self.out / "runs").iterdir()).name
        t = datetime.now(timezone.utc)
        write_jsonl(self.cfg / "projects" / "x" / "s1.jsonl", [
            assistant("s1", self.repo.resolve(), t, "m1", output_tokens=1)])
        self.run_bench("finish", run_id)
        self.run_bench("score", run_id, "8", "--hard-fail")
        row = read_csv(self.out / "results.csv")[0]
        self.assertEqual((row["score"], row["hard_fail"]), ("0", "1"))

    def test_headless_launch_reads_harness_cost(self):
        """Variant B with a stand-in claude: bench passes the prompt, keeps the JSON result and
        reads total_cost_usd and session_id from it, then finds that session's log."""
        (self.repo / ".git" / bench.BENCH_MARK).touch()
        fake = Path(self.tmp.name) / "fake-claude"
        log = self.cfg / "projects" / bench.encode_project_dir(self.repo.resolve()) / "hs.jsonl"
        fake.write_text(f"""#!{sys.executable}
import json, os, sys, datetime
assert sys.argv[1] == "-p" and sys.argv[2] == "Fix PROJ-1\\n", sys.argv
t = datetime.datetime.now(datetime.timezone.utc).isoformat()
os.makedirs({str(log.parent)!r}, exist_ok=True)
with open({str(log)!r}, "w") as f:
    f.write(json.dumps({{"type": "assistant", "sessionId": "hs", "cwd": os.getcwd(), "timestamp": t,
        "message": {{"id": "m1", "model": "claude-sonnet-5-5", "usage": {{"output_tokens": 100000}}}}}}) + "\\n")
print(json.dumps({{"type": "result", "total_cost_usd": 1.25, "session_id": "hs"}}))
""")
        fake.chmod(0o755)
        self.env["AGENT_KIT_CLAUDE"] = str(fake)
        r = self.run_bench("start", "1", "--variant", "B", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        row = read_csv(self.out / "results.csv")[0]
        self.assertEqual((row["cost_usd_harness"], row["cost_usd_est"]), ("1.2500", "1.0000"))
        self.assertEqual(row["models_used"], "claude-sonnet-5-5")

    def test_where_lists_kit_folder(self):
        r = self.run_bench("where", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(bench.encode_project_dir(KIT), r.stdout)
        self.assertIn(bench.encode_project_dir(self.repo.resolve()), r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
