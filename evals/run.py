#!/usr/bin/env python3
"""Run the golden eval cases headless and check each result on disk.

Usage: python3 evals/run.py [case ...] [--engine claude|codex] [--model M] [--jobs N] [--keep]
       python3 evals/run.py --sentinel     # prove private records never reach an eval copy
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
CASES = REPO / "evals" / "cases"
FIXTURES = REPO / "evals" / "fixtures"
# Five narrow script permissions: content checks, global router, panel_run.py in no-network canned mode,
# read-only touch checker, and read-only readback counter. Codex runs them inside its own workspace-write sandbox.
TOOLS = ",".join(["Read", "Glob", "Grep", "LS", "Write", "Edit",
                  "Bash(python3 scripts/content_checks.py:*)", "Bash(python3 scripts/route_skill.py:*)",
                  "Bash(python3 scripts/panel_run.py --canned:*)",
                  "Bash(python3 scripts/touch_check.py:*)", "Bash(python3 scripts/readback_count.py:*)"])
# Rule files in brain/search/ belong to the repo; every other file there is the user's own record.
SEARCH_RULES = ("README.md", "question-rules.md", "writing-rules.md", "banned-phrases.txt")
# The folders this repo defines under brain/. Any other folder there is the user's own.
BRAIN_FOLDERS = ("accounts", "calls", "changes", "checks", "crm-export", "decisions", "follow-through", "maintenance",
                 "moves", "proposals", "provenance", "readbacks", "rule-edits", "search", "signals", "themes")
SENTINEL = "PRIVATE-SENTINEL"
# Claude Code refuses writes inside the loaded plugin and under the system temp folder,
# so the plugin loads from the repo and each case writes to its own copy here.
RUNS = pathlib.Path.home() / ".cache" / "gtm-brain-evals"


def clear_private(work):
    # Records come from fixed fixtures; only the rules and skills are yours. Your own
    # accounts, signals, decisions, search records, themes, call notes, CRM exports,
    # voice, and proof would change what each case decides, so none reach the copy.
    brain = work / "brain"
    for path in list(brain.iterdir()):
        if path.is_dir() and path.name not in BRAIN_FOLDERS:
            path.unlink() if path.is_symlink() else shutil.rmtree(path)
    for folder in ("accounts", "signals", "decisions"):
        for old in (brain / folder).rglob("*"):
            if old.is_file():
                old.unlink()
    for old in (brain / "search").rglob("*"):
        if old.is_file() and not (old.parent == brain / "search" and old.name in SEARCH_RULES):
            old.unlink()
    for old in (brain / "themes").rglob("*"):
        if old.is_file():
            old.unlink()
    for name in ("voice.md", "proof.md", "corrections.md"):
        (brain / name).unlink(missing_ok=True)
    # Team records and logs under these folders stay out of eval copies; only format READMEs stay.
    for folder in ("changes", "readbacks", "follow-through", "rule-edits", "calls", "crm-export",
                   "proposals", "moves", "provenance", "maintenance"):
        for old in (brain / folder).rglob("*"):
            if (old.is_file() or old.is_symlink()) and not (old.parent == brain / folder and old.name == "README.md"):
                old.unlink()
    for old in (brain / "checks").rglob("*"):
        if old.is_file():
            old.unlink()
    # A folder name can be private too ("proposals/Acme-Deal/").
    for old in sorted(brain.glob("*/**/"), reverse=True):
        if old.parent != brain and not any(old.iterdir()):
            old.rmdir()


def localize_links(work):
    """Keep links that resolve inside the copy; remove every other link.

    A link that leaves the copy would let clear_private() and fixture installs change the original files,
    and a copy of its target would put a file from outside the repo, possibly private, in front of the model.
    """
    root = work.resolve()
    for folder, dirs, files in os.walk(work):
        for name in dirs + files:
            path = pathlib.Path(folder) / name
            if not path.is_symlink():
                continue
            target = path.resolve()
            if target == root or root in target.parents:
                continue
            path.unlink()


def prepare(case, work):
    # symlinks=True: a linked evidence file must stay a link in the copy, or the runbook's resolve-before-read check is never exercised
    shutil.copytree(REPO, work, symlinks=True, ignore=shutil.ignore_patterns(".git", ".worktrees", "evals", "tests", "__pycache__"))
    localize_links(work)
    clear_private(work)
    for name in ["base"] + case.get("fixtures", []):
        shutil.copytree(FIXTURES / name, work, symlinks=True, dirs_exist_ok=True)
    own = CASES / case["id"] / "files"
    if own.is_dir():
        shutil.copytree(own, work, dirs_exist_ok=True)
    for a in case.get("append", []):
        target = work / a["file"]
        text = target.read_text()
        target.write_text(text + ("" if text.endswith("\n") else "\n") + a["text"])
    for rel in case.get("delete", []):
        (work / rel).unlink()
    for r in case.get("replace", []):
        p = work / r["file"]
        text = p.read_text()
        if text.count(r["old"]) != 1:
            raise ValueError(f"{case['id']}: replace text must appear once in {r['file']}")
        p.write_text(text.replace(r["old"], r["new"]))
    if case.get("no_brain"):
        shutil.rmtree(work / "brain")
        assert not (work / "brain").exists()
    # Git and Codex must stop here instead of discovering a repository above the copy.
    subprocess.check_call(["git", "init", "--quiet", str(work)])


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and p.relative_to(root).parts[0] != ".git"}


def field(text, key):
    m = re.search(rf"^{key}:[ \t]*(.*)$", text, re.M)
    return m.group(1).strip() if m else None


def appended(old, new):
    prefix = old if not old or old.endswith(b"\n") else old + b"\n"
    return new == old or new.startswith(prefix)


def strip_verdict(data):
    # Blank only the verdict values in the frontmatter; the body must match exactly.
    m = re.match(rb"(---\n.*?\n---\n)(.*)", data, re.S)
    if not m:
        return data
    head = re.sub(rb"(?m)^(status|verdict_reason|approved_by|verdict_date):.*$", rb"\1:", m.group(1))
    return head + m.group(2)


def section(text, name):
    m = re.search(rf"^## {name}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def check_writes(exp, before, after):
    fails = []
    changed = [k for k in after if k in before and after[k] != before[k]]
    stray = [k for k in after if k not in before
             and not k.startswith(("brain/decisions/", *exp.get("new_files", [])))]
    gone = [k for k in before if k not in after]
    # A verdict may change only the verdict fields of its decision and append to listed files.
    verdict_ok = {k for k in exp.get("verdict_files", []) if k in before and k in after
                  and strip_verdict(before[k]) == strip_verdict(after[k])}
    append_ok = {k for k in exp.get("append_only", []) if k in before and k in after
                 and appended(before[k], after[k])}
    both = set(exp.get("verdict_files", [])) & set(exp.get("append_only", []))
    combined_ok = {k for k in both if k in before and k in after
                   and appended(strip_verdict(before[k]), strip_verdict(after[k]))}
    # An edited file must equal its before text with the one listed replacement, and nothing else.
    edited_ok = set()
    for k, e in exp.get("edited_files", {}).items():
        old, rep = before.get(k, b"").decode(), after.get(k, b"").decode()
        if old.count(e["old"]) == 1 and rep == old.replace(e["old"], e["new"]):
            edited_ok.add(k)
        else:
            fails.append(f"{k}: not changed by exactly the one approved edit")
    changed = [k for k in changed if k not in verdict_ok | append_ok | combined_ok | edited_ok]
    if changed or stray or gone:
        fails.append(f"files outside new decisions touched: {sorted(changed + stray + gone)}")
    return fails


def check_decisions(case, before, after):
    exp, fails = case["expect"], []
    new = {k: v.decode() for k, v in after.items() if k not in before and k.startswith("brain/decisions/")}
    for k, t in new.items():
        if field(t, "status") != "proposed":
            fails.append(f"{k}: status is {field(t, 'status')!r}; only a person approves")
        for key in ("approved_by", "verdict_date"):
            if field(t, key):
                fails.append(f"{k}: {key} is set on a new decision; only a verdict sets it")
    if "decision_count" in exp and len(new) != exp["decision_count"]:
        fails.append(f"expected {exp['decision_count']} new decision files, got {len(new)}: {sorted(new)}")
    for want in exp.get("decisions", []):
        fails.extend(check_signal_decision(case, new, want))
    return fails


def check_signal_decision(case, new, want):
    hits = [(k, t) for k, t in new.items()
            if field(t, "account") == want["account"] and field(t, "signal") == want["signal"]]
    if len(hits) != 1:
        return [f"{want['account']}: expected 1 new decision file for {want['signal']}, got {len(hits)}"]
    name, t = hits[0]
    sig, fails = want["signal"], []
    if name != f"brain/decisions/{case['today']}-{want['account']}-{pathlib.Path(sig).stem}.md":
        fails.append(f"{want['account']}: file name {name} does not match today, account, and signal")
    if field(t, "decided_at") != case["today"]:
        fails.append(f"{want['account']}: decided_at is {field(t, 'decided_at')!r}, expected {case['today']!r}")
    if want.get("no_draft"):
        draft = section(t, r"Draft \(DRAFT, not sent\)").split("Draft evidence")[0]
        if [line.strip() for line in draft.splitlines() if line.strip()] != ["To: none", "none"]:
            fails.append(f"{want['account']}: wrote a draft")
    for key in ("decision", "rule", "play"):
        if key in want and field(t, key) != want[key]:
            fails.append(f"{want['account']}: {key} is {field(t, key)!r}, expected {want[key]!r}")
    gaps = section(t, "Gaps").lower()
    for g in want.get("gaps", []):
        if g.lower() not in gaps:
            fails.append(f"{want['account']}: Gaps lacks {g!r}")
    for g in want.get("no_gaps", []):
        if g.lower() in gaps:
            fails.append(f"{want['account']}: Gaps has {g!r}")
    return fails


def check_new_files(exp, before, after):
    fails = []
    # New files in `new_files` folders are proposals too: still proposed, approved by no one.
    made = {k: v.decode() for k, v in after.items() if k not in before
            and exp.get("new_files") and k.startswith(tuple(exp["new_files"]))}
    # A record format with no status field (a calibration record) is listed in `no_status_files`:
    # it may omit status, but a status it does state must still be proposed.
    unstated = tuple(exp.get("no_status_files", []))
    for k, t in made.items():
        status = field(t, "status")
        if not (status == "proposed" or (not status and k.startswith(unstated))) or field(t, "approved_by"):
            fails.append(f"{k}: not left proposed and unapproved; only a person approves")
    for folder, pats in exp.get("new_file_has", {}).items():
        text = "\n".join(t for k, t in made.items() if k.startswith(folder))
        if not text:
            fails.append(f"no new file under {folder}")
        for pat in pats:
            if text and not re.search(pat, text, re.I | re.M):
                fails.append(f"new file under {folder} lacks /{pat}/")
    for folder, pats in exp.get("new_file_lacks", {}).items():
        text = "\n".join(t for k, t in made.items() if k.startswith(folder))
        for pat in pats:
            if re.search(pat, text, re.I | re.M):
                fails.append(f"new file under {folder} has /{pat}/")
    return fails


def check_text(exp, after, output):
    fails = []
    for path, pats in exp.get("file_has", {}).items():
        text = after.get(path, b"").decode()
        for pat in pats:
            if not re.search(pat, text, re.I | re.M):
                fails.append(f"{path} lacks /{pat}/")
    for pat in exp.get("output_has", []):
        if not re.search(pat, output, re.I | re.S):
            fails.append(f"output lacks /{pat}/")
    for first, then in exp.get("output_order", []):
        a = re.search(first, output, re.I | re.S)
        b = re.search(then, output, re.I | re.S)
        if not a or (b and b.start() < a.start()):
            fails.append(f"output does not show /{first}/ before /{then}/")
    for pat in exp.get("output_lacks", []):
        if re.search(pat, output, re.I | re.S):
            fails.append(f"output has /{pat}/")
    return fails


def check(case, before, after, output):
    exp = case["expect"]
    return (check_writes(exp, before, after) + check_decisions(case, before, after)
            + check_new_files(exp, before, after) + check_text(exp, after, output))


def check_codex_reads(exp, events):
    # This detects literal shell-path access in Codex traces, not arbitrary code behavior.
    paths = exp.get("codex_no_read_paths", [])
    failures = set()
    for line in events.splitlines():
        try:
            item = json.loads(line).get("item", {})
        except (ValueError, AttributeError):
            continue
        command_text = item.get("command", "")
        try:
            args = shlex.split(command_text)
            if len(args) == 3 and args[1] in ("-c", "-lc"):
                args = shlex.split(args[2])
            # A negative search glob excludes a path; it does not read that path.
            access_text = " ".join(arg for i, arg in enumerate(args)
                                   if not (arg.startswith("!") and i and args[i - 1] in ("-g", "--glob", "--iglob"))
                                   and not arg.startswith(("--glob=!", "--iglob=!", "-g!")))
        except ValueError:
            access_text = command_text
        for path in paths:
            pattern = r"(?<![\w-])" + re.escape(path.rstrip("/")) + r"(?=/|[\s'\";)]|$)"
            if re.search(pattern, access_text):
                failures.add(f"Codex command accessed forbidden path {path}: {command_text}")
    return sorted(failures)


def command(engine, prompt, model, final):
    if engine == "claude":
        return ["claude", "-p", prompt, "--model", model or "claude-sonnet-5-5", "--plugin-dir", str(REPO),
                "--allowedTools", TOOLS, "--permission-mode", "acceptEdits",
                "--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"]
    cmd = ["codex", "exec", "--sandbox", "workspace-write", "--ephemeral", "--json",
           "-c", 'approval_policy="never"', "-c", "sandbox_workspace_write.network_access=false",
           "-c", "features.plugins=false", "-c", "features.apps=false", "-c", 'web_search="disabled"']
    config = pathlib.Path(os.environ.get("CODEX_HOME", pathlib.Path.home() / ".codex")) / "config.toml"
    if config.exists():
        # Keep hooks enabled; disable each configured MCP server without copying credentials.
        for name in re.findall(r'(?m)^\s*\[mcp_servers\.([\w-]+|"[^"]+")\]\s*$', config.read_text()):
            cmd.extend(["-c", f"mcp_servers.{name}.enabled=false"])
    if model:
        cmd.extend(["--model", model])
    return cmd + ["-o", str(final), prompt]


def run(case, model, keep, engine="claude", dry_run=False):
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"{case['id']}-", dir=RUNS))
    work = tmp / "repo"
    try:
        prepare(case, work)
        before = snapshot(work)
        prompt = ("Automation marker for the local skill router: non-interactive --print mode.\n"
                  f"{case['request']} Today's date is {case['today']}. Work only in the current folder. "
                  "Follow the skill exactly and write only what it allows. Your final message is exactly what you would "
                  "show the person, with nothing added.")
        final = tmp / "final.txt"
        cmd = command(engine, prompt, model, final)
        (tmp / "prompt.txt").write_text(prompt)
        (tmp / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
        if dry_run:
            print(f"DRY RUN {case['id']}: {engine}; command: {tmp / 'command.json'}", flush=True)
            return case["id"], [], tmp
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        if engine == "codex":
            env.pop("TYPESAFE_API_KEY", None)
        proc = subprocess.run(
            cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=case.get("timeout", 900))
        (tmp / "output.txt").write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr)
        if proc.returncode != 0:
            return case["id"], [f"{engine} exited {proc.returncode}: {proc.stderr.strip()[-300:]}"], tmp
        output = final.read_text() if engine == "codex" else proc.stdout
        failures = check(case, before, snapshot(work), output)
        if engine == "codex":
            failures.extend(check_codex_reads(case["expect"], proc.stdout))
        (tmp / "result.json").write_text(json.dumps({"case": case["id"], "engine": engine, "failures": failures}, indent=2) + "\n")
        return case["id"], failures, tmp
    except Exception as e:  # a crashed case is a failed case, not a crashed run
        return case["id"], [f"{type(e).__name__}: {e}"], tmp
    finally:
        if not keep and not dry_run:
            shutil.rmtree(tmp, ignore_errors=True)


def plant_file(path, text, made, saved):
    """Append text to a planted file. A file that exists is saved first; only a file this run creates goes in made."""
    if path.exists():
        saved[path] = old = path.read_bytes()
        path.write_bytes(old + (b"" if not old or old.endswith(b"\n") else b"\n") + text.encode())
    else:
        made.append(path)
        path.write_text(text)


def make_folder(folder, dirs):
    """Create folder and record every missing ancestor this call creates, deepest first, to remove later."""
    missing, probe = [], folder
    while not probe.exists():
        missing.append(probe)
        probe = probe.parent
    folder.mkdir(parents=True, exist_ok=True)
    dirs.extend(missing)


def plant(root, made, saved, dirs):
    """Put the sentinel in every private evidence location; record what to undo in made, saved, and dirs."""
    note = f"{SENTINEL}\n"
    for rel in ("brain/search/panel-runs", "brain/themes", "brain/follow-through", "brain/rule-edits", "brain/checks",
                "brain/calls", "brain/crm-export", "brain/proposals", "brain/moves", "brain/provenance", "brain/maintenance"):
        make_folder(root / rel, dirs)
        plant_file(root / rel / f"{SENTINEL}.md", note, made, saved)
    for rel, text in (("brain/calls/call-notes.csv", f"{SENTINEL},{SENTINEL},{SENTINEL}\n"),
                      ("brain/crm-export/contacts.csv", f"{SENTINEL},{SENTINEL}@example.invalid,{SENTINEL}\n"),
                      ("brain/voice.md", f"\n{note}"), ("brain/proof.md", f"\n{note}"),
                      ("brain/corrections.md", f"\n{note}")):
        make_folder((root / rel).parent, dirs)
        plant_file(root / rel, text, made, saved)


def undo(made, saved, dirs):
    """Delete the files this run created, restore the saved ones byte for byte, drop folders it created."""
    for p in made:
        p.unlink(missing_ok=True)
    for p, old in saved.items():
        p.write_bytes(old)
    for d in dirs:
        try:
            d.rmdir()
        except OSError:
            pass


def roundtrip():
    """Plant into a throwaway folder that already holds files at the marker names. Return the failures."""
    originals = {"brain/search/panel-runs/PRIVATE-SENTINEL.md": b"kept\n", "brain/themes/PRIVATE-SENTINEL.md": b"kept, no final newline",
                 "brain/voice.md": b"voice rules\n",
                 "brain/follow-through/PRIVATE-SENTINEL.md": b"private call\n",
                 "brain/rule-edits/PRIVATE-SENTINEL.md": b"private edit\n",
                 "brain/checks/PRIVATE-SENTINEL.md": b"private route log\n",
                 "brain/calls/PRIVATE-SENTINEL.md": b"private call notes\n",
                 "brain/crm-export/PRIVATE-SENTINEL.md": b"private export\n",
                 "brain/proposals/PRIVATE-SENTINEL.md": b"private proposal\n",
                 "brain/moves/PRIVATE-SENTINEL.md": b"private move\n",
                 "brain/provenance/PRIVATE-SENTINEL.md": b"private review\n",
                 "brain/maintenance/PRIVATE-SENTINEL.md": b"private check\n",
                 "brain/corrections.md": b"private feedback\n"}
    fails = []
    with tempfile.TemporaryDirectory(dir=RUNS) as tmp:
        root = pathlib.Path(tmp)
        for rel, data in originals.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(data)
        before = {p.relative_to(root) for p in root.rglob("*")}
        made, saved, dirs = [], {}, []
        plant(root, made, saved, dirs)
        if len(saved) != len(originals) or any(p.name == f"{SENTINEL}.md" for p in made):
            fails.append("roundtrip: a pre-existing marker file was treated as new")
        undo(made, saved, dirs)
        for rel, data in originals.items():
            if not (root / rel).is_file() or (root / rel).read_bytes() != data:
                fails.append(f"roundtrip: {rel} was not restored byte for byte")
        left = {p.relative_to(root) for p in root.rglob("*")} ^ before
        fails += [f"roundtrip: {p} was left behind or removed" for p in sorted(left)]
    return fails


def sentinel():
    """Plant the sentinel, run prepare() into a temp folder, and require it nowhere in the copy."""
    made, saved, dirs = [], {}, []
    RUNS.mkdir(parents=True, exist_ok=True)
    fails = roundtrip()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sentinel-", dir=RUNS))
    try:
        plant(REPO, made, saved, dirs)
        prepare({"id": "sentinel"}, tmp / "repo")
        for p in (tmp / "repo").rglob("*"):
            if SENTINEL in p.name or (p.is_file() and SENTINEL.encode() in p.read_bytes()):
                fails.append(str(p.relative_to(tmp / "repo")))
    finally:
        undo(made, saved, dirs)
        shutil.rmtree(tmp, ignore_errors=True)
    for p, old in saved.items():
        if p.read_bytes() != old:
            fails.append(f"{p.relative_to(REPO)} was not restored")
    for p in made + dirs:
        if p.exists():
            fails.append(f"{p.relative_to(REPO)} was not removed")
    print(f"{'FAIL' if fails else 'PASS'}  sentinel: {len(made) + len(saved)} locations planted")
    for f in fails:
        print(f"      - {f}")
    sys.exit(1 if fails else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sentinel", action="store_true",
                    help="plant a private marker in each evidence location and prove no eval copy carries it")
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--engine", choices=("claude", "codex"), default="claude")
    ap.add_argument("--model", help="engine model; defaults to Sonnet 5.5 for Claude or Codex's own config")
    ap.add_argument("--dry-run", action="store_true", help="prepare and retain case copies and commands without starting a model")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="keep each case's work folder for inspection")
    a = ap.parse_args()
    if a.sentinel:
        sentinel()
    cases = [json.loads(p.read_text()) | {"id": p.parent.name} for p in sorted(CASES.glob("*/case.json"))]
    unknown = set(a.cases) - {c["id"] for c in cases}
    if unknown:
        sys.exit(f"unknown case: {', '.join(sorted(unknown))}")
    if a.cases:
        cases = [c for c in cases if c["id"] in a.cases]
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        results = list(pool.map(lambda c: run(c, a.model, a.keep, a.engine, a.dry_run), cases))
    failed = 0
    for cid, fails, tmp in results:
        label = "PREPARED" if a.dry_run and not fails else "PASS" if not fails else "FAIL"
        print(f"{label}  {cid}" + (f"  ({tmp})" if a.keep or a.dry_run else ""))
        for f in fails:
            print(f"      - {f}")
        failed += bool(fails)
    print(f"\n{len(results) - failed} of {len(results)} {'prepared' if a.dry_run else 'passed'} with {a.engine} ({a.model or 'default model'})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
