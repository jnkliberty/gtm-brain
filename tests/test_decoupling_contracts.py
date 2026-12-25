"""Regression tests for decoupled scripts, single-source thresholds, and lower-triangular boundaries."""
import csv
import http.server
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import unittest

REPO = pathlib.Path(__file__).parents[1]


def _load_script(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TouchCheckCLITests(unittest.TestCase):
    def _write_fixture(self, base: pathlib.Path, sup_rows, tch_rows, bom=False):
        sup_p = base / "suppression.csv"
        tch_p = base / "touches.csv"
        src_p = base / "sources.md"
        rul_p = base / "touch-rules.md"
        sup_cols = ["suppression_id", "scope", "email", "linkedin_url", "company_domain",
                    "reason", "recorded_at", "expires_at", "source"]
        tch_cols = ["touch_id", "contact_id", "company_id", "company_domain", "email", "linkedin_url",
                    "channel", "direction", "play", "change_id", "sent_at", "delivery_status",
                    "replied_at", "reply_class", "meeting_booked_at", "sender", "source"]
        enc = "utf-8-sig" if bom else "utf-8"
        with sup_p.open("w", newline="", encoding=enc) as fh:
            csv.writer(fh).writerows([sup_cols] + sup_rows)
        with tch_p.open("w", newline="", encoding=enc) as fh:
            csv.writer(fh).writerows([tch_cols] + tch_rows)
        src_p.write_text(
            "| Fact | Truth lives in | Owner | How skills read it | Fresh for (days) | Last checked |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| Outreach touches and replies | Sending tool | Sales lead | `touches.csv`, export dated 2026-09-28 | 7 | 2026-09-28 |\n"
            "| Suppression list | Sending tool | Sales lead | `suppression.csv`, export dated 2026-09-28 | 7 | 2026-09-28 |\n",
            encoding="utf-8",
        )
        rul_p.write_text("## Thresholds\n\n- threshold recent-touch-days: 30\n", encoding="utf-8")
        return sup_p, tch_p, src_p, rul_p

    def test_cli_isolated_fixture_bom_company_domain_and_future_touch(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            sup_p, tch_p, src_p, rul_p = self._write_fixture(
                base,
                sup_rows=[
                    ["S01", "company", "", "", "parentcorp.example", "customer", "2026-08-04", "", "crm"],
                ],
                tch_rows=[
                    ["T01", "", "", "tailspinair.example", "ken@tailspinair.example", "", "email", "outbound",
                     "first-gtm-hire", "", "2026-09-14", "delivered", "2026-09-17", "opt-out", "", "sam", "seq"],
                    ["T02", "", "", "future.example", "fut@future.example", "", "email", "outbound",
                     "first-gtm-hire", "", "2026-10-15", "sent", "", "", "", "sam", "seq"],
                ],
                bom=True,
            )
            people_file = base / "people.json"
            people_file.write_text(json.dumps([
                {"id": "1", "name": "Ken", "email": "ken@tailspinair.example"},
                {"id": "2", "name": "Sub Rep", "company_domain": "sub.example", "email": "rep@parentcorp.example"},
                {"id": "3", "name": "Future", "email": "fut@future.example"},
                {"id": "4", "name": "Clean", "email": "ok@clean.example", "contact_id": 900},
            ]), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts/touch_check.py"),
                 "--today", "2026-10-02", "--suppression", str(sup_p), "--touches", str(tch_p),
                 "--sources", str(src_p), "--rules", str(rul_p), "--people-json", str(people_file)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            by_id = {p["id"]: p for p in out["people"]}
            self.assertTrue(out["coverage"]["all_fresh"])
            self.assertEqual(by_id["1"]["status"], "blocked")
            self.assertEqual(by_id["1"]["proposed_suppression_rows"][0]["source"], "T01")
            self.assertEqual(by_id["2"]["status"], "blocked")
            self.assertIn("touch-suppress-company", by_id["2"]["rule_ids"])
            self.assertEqual(by_id["3"]["status"], "unknown")
            self.assertEqual(by_id["4"]["status"], "clear")

    def test_cli_unknown_scope_and_non_canonical_optout_never_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            sup_p, tch_p, src_p, rul_p = self._write_fixture(
                base,
                sup_rows=[
                    ["S10", "team", "", "", "badscope.example", "opt-out", "2026-09-01", "", "crm"],
                ],
                tch_rows=[
                    ["T10", "", "", "alt.example", "unsub@alt.example", "", "email", "outbound",
                     "first-gtm-hire", "", "2026-09-10", "delivered", "2026-09-11", "unsubscribe", "", "sam", "seq"],
                ],
            )
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts/touch_check.py"),
                 "--today", "2026-10-02", "--suppression", str(sup_p), "--touches", str(tch_p),
                 "--sources", str(src_p), "--rules", str(rul_p),
                 "--person", json.dumps({"id": "c", "email": "clean@clean.example"}),
                 "--person", json.dumps({"id": "u", "email": "unsub@alt.example"})],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            by_id = {p["id"]: p for p in out["people"]}
            self.assertFalse(out["coverage"]["suppression"]["fresh"])
            self.assertEqual(by_id["c"]["status"], "unknown")
            self.assertEqual(by_id["u"]["status"], "blocked")

    def test_optout_found_through_the_email_or_url_on_a_contact_id_touch(self):
        row = ["", "", "", "email", "outbound", "x", "", "2026-01-10", "delivered", "", "", "", "sam", "seq"]
        with tempfile.TemporaryDirectory() as tmp:
            sup_p, tch_p, src_p, rul_p = self._write_fixture(
                pathlib.Path(tmp),
                sup_rows=[["S1", "person", "a@b.example", "", "", "opt-out", "2026-09-01", "", "crm"],
                          ["S2", "person", "", "linkedin.com/in/x2", "", "opt-out", "2026-09-01", "", "crm"],
                          ["S3", "company", "", "", "blocked.example", "opt-out", "2026-09-01", "", "crm"]],
                tch_rows=[["T1", "X1", "", "", "A@b.example"] + row[2:],
                          ["T2", "X2", "", "", "", "https://www.linkedin.com/in/x2/"] + row[3:],
                          ["T3", "X3", "", "", "ok@b.example"] + row[2:],
                          ["T4", "X4", "", "", "pat@blocked.example"] + row[2:],
                          ["T5", "X5", "", "", "lee@blocked.example"] + row[2:]],
            )
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts/touch_check.py"),
                 "--today", "2026-10-02", "--suppression", str(sup_p), "--touches", str(tch_p),
                 "--sources", str(src_p), "--rules", str(rul_p),
                 *(a for i in ("X1", "X2", "X3", "X4") for a in ("--person", json.dumps({"id": i, "contact_id": i}))),
                 # X5 moved from blocked.example to a new employer.
                 "--person", json.dumps({"id": "X5", "contact_id": "X5", "email": "lee@new.example"})],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            status = {p["id"]: p["status"] for p in json.loads(proc.stdout)["people"]}
            self.assertEqual(status, {"X1": "blocked", "X2": "blocked", "X3": "clear", "X4": "blocked", "X5": "clear"})

    def test_cli_malformed_person_and_header_only_proposal(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts/touch_check.py"),
             "--today", "2026-10-02", "--person", "{bad-json"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            sup_p, tch_p, src_p, rul_p = self._write_fixture(base, [], [])
            prop = base / "prop.md"
            prop.write_text(
                "| Object | Record ID | Field | Old value | New value |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| contact | C1 | create record | (blank) | Sam Lee, acme.example, sam@acme.example |\n"
                "| contact | C2 | create record | (blank) | Kai Weber, https://www.linkedin.com/in/kai-weber, blocked-co.de |\n"
                "| contact | C3 | create record | (blank) | No Domain, https://www.linkedin.com/in/no-domain |\n",
                encoding="utf-8",
            )
            sup_p, tch_p, src_p, rul_p = self._write_fixture(
                base,
                [["S1", "company", "", "", "blocked-co.de", "customer", "2026-09-01", "", "crm"]],
                [],
            )
            proc2 = subprocess.run(
                [sys.executable, str(REPO / "scripts/touch_check.py"),
                 "--today", "2026-10-02", "--suppression", str(sup_p), "--touches", str(tch_p),
                 "--sources", str(src_p), "--rules", str(rul_p), "--proposal", str(prop)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            out = json.loads(proc2.stdout)
            by_id = {p["id"]: p for p in out["people"]}
            self.assertEqual(by_id["C1"]["status"], "clear")
            self.assertEqual(by_id["C2"]["status"], "blocked")
            self.assertIn("touch-suppress-company", by_id["C2"]["rule_ids"])
            self.assertEqual(by_id["C3"]["status"], "unknown")


class RouteSkillAndContentChecksTests(unittest.TestCase):
    def test_route_skill_runs_standalone_without_key(self):
        env = {k: v for k, v in os.environ.items() if k != "TYPESAFE_API_KEY"}
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts/route_skill.py"),
             "Record my approval on a decision", "--skills", str(REPO / "skills")],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["judged_by"], "agent")
        self.assertEqual(out["jev_error"], "no_key")

    def test_content_checks_no_longer_owns_route_subcommand(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts/content_checks.py"), "route", "hello"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 1)

    def test_content_checks_reads_live_thresholds_from_writing_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "brain/search").mkdir(parents=True)
            rules = root / "brain/search/writing-rules.md"
            rules.write_text("## Thresholds\n\n- threshold repeat-limit: 1\n- threshold sentence-limit: 5\n", encoding="utf-8")
            draft = root / "draft.md"
            draft.write_text("Fast robots win. Fast robots win.\nOne two three four five six.\n", encoding="utf-8")
            out = root / "brain/search/checks/out.json"
            env = {k: v for k, v in os.environ.items() if k != "TYPESAFE_API_KEY"}
            proc = subprocess.run(
                [sys.executable, str(REPO / "scripts/content_checks.py"), "check", str(draft),
                 "--root", str(root), "--out", str(out)],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["thresholds"], {"repeat-limit": 1, "sentence-limit": 5})
            self.assertEqual(len(report["repeated_phrases"]), 1)
            self.assertEqual(len(report["long_sentences"]), 1)

    def test_jev_client_refuses_http_and_redirects(self):
        jc = _load_script("jev_client")
        res = jc.ask_jev(
            {"key": "secret", "endpoint": "http://insecure.example/v1", "model": "jev"},
            jc.make_state("g", {}, [], []),
            {"q": jc.noul_spec("yes?")},
        )
        self.assertEqual(res["error"], "malformed")

        # Non-latin-1 key must return malformed rather than raising UnicodeEncodeError
        def _latin1_check(req, timeout=None):
            req.get_header("Authorization").encode("latin-1")
            raise AssertionError("should have raised UnicodeEncodeError")

        res_bad_key = jc.ask_jev(
            {"key": "bad-\u2603-key", "endpoint": "https://api.typesafe.ai/v1/systemone", "model": "jev"},
            jc.make_state("g", {}, [], []),
            {"q": jc.noul_spec("yes?")},
            opener=_latin1_check,
        )
        self.assertEqual(res_bad_key["error"], "malformed")

        class _Redirect(http.server.BaseHTTPRequestHandler):
            seen_paths = []
            def do_POST(self):
                type(self).seen_paths.append(self.path)
                self.send_response(307)
                self.send_header("Location", "/other")
                self.send_header("Content-Length", "0")
                self.end_headers()
            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), _Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            req = __import__("urllib.request").request.Request(url, data=b"{}", method="POST")
            with self.assertRaises(jc.JevError) as ctx:
                jc.fetch(req, jc._SAFE_OPENER)
            self.assertEqual(ctx.exception.category, "malformed")
            self.assertEqual(_Redirect.seen_paths, ["/v1"])
        finally:
            server.shutdown()
            server.server_close()


class AxiomaticDecouplingInvariantTests(unittest.TestCase):
    def test_zero_duplicate_rule_ids_across_brain_markdown(self):
        rule_defs: dict[str, list[str]] = {}
        for p in sorted((REPO / "brain").rglob("*.md")):
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                for m in re.finditer(
                    r"(?:^[-*]\s+(?:\*\*)?`([a-z]+-[a-z0-9-]+)`(?:\*\*)?\s*:|^\d+\.\s+\*\*`([a-z]+-[a-z0-9-]+)`|^\|\s*`([a-z]+-[a-z0-9-]+)`\s*\|)",
                    line,
                ):
                    rid = m.group(1) or m.group(2) or m.group(3)
                    rule_defs.setdefault(rid, []).append(f"{p.relative_to(REPO)}:{i}")
        dups = {k: v for k, v in rule_defs.items() if len(v) > 1}
        self.assertEqual(dups, {}, f"duplicate rule IDs found: {dups}")

    def test_post_call_rules_match_verbatim_and_are_isolated_from_plays(self):
        plays = (REPO / "brain/plays.md").read_text(encoding="utf-8")
        post_call = (REPO / "brain/post-call-rules.md").read_text(encoding="utf-8")
        ft_skill = (REPO / "skills/follow-through/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("follow-through-", plays)
        rule_lines = [line for line in post_call.splitlines() if line.startswith("- `follow-through-")]
        self.assertEqual(len(rule_lines), 4)
        for line in rule_lines:
            self.assertIn(line, ft_skill, f"follow-through/SKILL.md drifted from brain/post-call-rules.md: {line}")
        for rel in ("skills/account-handoff/SKILL.md", "skills/signal-sweep/SKILL.md"):
            self.assertNotIn("decisions/follow-through", (REPO / rel).read_text(encoding="utf-8"))

    def test_no_skill_or_case_expects_direct_policy_edits(self):
        for p in sorted((REPO / "skills").glob("*/SKILL.md")):
            self.assertNotIn("Rule edit applied:", p.read_text(encoding="utf-8"))
        for p in sorted((REPO / "evals/cases").glob("*/case.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            exp = data.get("expect", {})
            for pat in exp.get("output_has", []):
                self.assertNotIn("Rule edit applied:", pat, f"{p.parent.name} still expects direct policy edit")
            if p.parent.name.startswith("start-here-") and "new_files" in exp:
                self.assertEqual(exp["new_files"], ["brain/checks/"], f"{p.parent.name} does not use brain/checks/")

    def test_catalog_matches_skills_and_eval_case_count(self):
        skills = sorted(p.parent.name for p in (REPO / "skills").glob("*/SKILL.md"))
        catalog = (REPO / "docs/catalog.md").read_text(encoding="utf-8")
        listed = re.findall(r"\[\s*([a-z0-9-]+)\s*\]\(\.\./skills/\1/SKILL\.md\)", catalog)
        self.assertEqual(sorted(listed), skills)
        case_count = len(list((REPO / "evals/cases").glob("*/case.json")))
        self.assertIn(f"{case_count} cases", catalog)


if __name__ == "__main__":
    unittest.main()
