#!/usr/bin/env python3
"""Check people against suppression.csv and touches.csv under brain/touch-rules.md. Standard library only.

Usage:
  python3 scripts/touch_check.py --today YYYY-MM-DD --candidates brain/crm-export/candidates-contacts.csv
  python3 scripts/touch_check.py --today YYYY-MM-DD --proposal brain/proposals/<file>.md
  python3 scripts/touch_check.py --today YYYY-MM-DD --person '{"name":"Dana Reyes","email":"dana@northwindrobotics.example","company_domain":"northwindrobotics.example"}'
  python3 scripts/touch_check.py --self-test

Prints JSON. Reads only; writes nothing. Every threshold comes from the Thresholds section of
brain/touch-rules.md, and default export dates and freshness limits come from brain/sources.md.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_RULES = ROOT / "brain" / "touch-rules.md"
DEFAULT_SOURCES = ROOT / "brain" / "sources.md"
DEFAULT_SUPPRESSION = ROOT / "brain" / "crm-export" / "suppression.csv"
DEFAULT_TOUCHES = ROOT / "brain" / "crm-export" / "touches.csv"

THRESHOLDS = ("recent-touch-days",)
SUPPRESSION_COLUMNS = [
    "suppression_id", "scope", "email", "linkedin_url", "company_domain",
    "reason", "recorded_at", "expires_at", "source",
]
TOUCHES_COLUMNS = [
    "touch_id", "contact_id", "company_id", "company_domain", "email", "linkedin_url",
    "channel", "direction", "play", "change_id", "sent_at", "delivery_status",
    "replied_at", "reply_class", "meeting_booked_at", "sender", "source",
]
ALLOWED_SCOPES = frozenset({"person", "company"})
ALLOWED_SUPPRESSION_REASONS = frozenset({"opt-out", "customer", "competitor", "owner-hold", "bounced", "legal"})
ALLOWED_REPLY_CLASSES = frozenset({"", "interest", "question", "referral", "rejection", "opt-out", "auto-reply"})
OPTOUT_LIKE = frozenset({"optout", "unsubscribe", "unsubscribed", "donotcontact", "dnc"})

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9.-]*linkedin[a-z0-9.-]*/[^\s,;|\)]+", re.I)
DOMAIN_RE = re.compile(r"\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}\b", re.I)


def as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or isinstance(value, (dict, list)):
        raise ValueError(f"expected text value, got {type(value).__name__}")
    return str(value)


def day(text: str | None) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(as_text(text).strip())
    except (ValueError, TypeError):
        return None


def norm_email(value) -> str:
    return as_text(value).strip().lower()


def norm_linkedin(value) -> str:
    raw = as_text(value).strip().lower()
    raw = re.sub(r"^https?://", "", raw)
    raw = re.sub(r"^www\.", "", raw)
    return raw.rstrip("/")


def norm_domain(value) -> str:
    raw = as_text(value).strip().lower()
    raw = re.sub(r"^https?://", "", raw)
    raw = re.sub(r"^www\.", "", raw)
    return raw.split("/", 1)[0].strip()


def person_domains(person: dict) -> list[str]:
    """Return every distinct normalized domain for the person (supplied domain(s) and email domain)."""
    domains: list[str] = []
    for raw in [person.get("company_domain")] + list(person.get("extra_domains") or []):
        dom = norm_domain(raw)
        if dom and dom not in domains:
            domains.append(dom)
    email = norm_email(person.get("email"))
    if "@" in email:
        edom = norm_domain(email.split("@", 1)[1])
        if edom and edom not in domains:
            domains.append(edom)
    return domains


def is_optout_like(raw: str) -> bool:
    collapsed = re.sub(r"[\s_-]+", "", (raw or "").strip().lower())
    return collapsed in OPTOUT_LIKE


def thresholds(path: str | os.PathLike = DEFAULT_RULES) -> dict[str, int]:
    """Read threshold values from the ## Thresholds section of brain/touch-rules.md."""
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SystemExit(f"cannot read the rules file {path}: {type(exc).__name__}")
    section = re.search(r"(?ms)^##[ \t]+Thresholds[ \t]*\n(.*?)(?=^#{1,2}[ \t]|\Z)", text)
    if not section:
        raise SystemExit(f"{path}: no '## Thresholds' section")
    found = re.findall(r"(?m)^- threshold ([a-z-]+):[ \t]*(.*?)[ \t]*$", section.group(1))
    names = [name for name, _ in found]
    for name in names:
        if names.count(name) > 1:
            raise SystemExit(f"{path}: threshold {name} appears {names.count(name)} times; keep one line")
    values: dict[str, int] = {}
    for name, number in found:
        if not re.fullmatch(r"\d+", number) or not 1 <= int(number) <= 3650:
            raise SystemExit(f"{path}: threshold {name} is {number!r}; use a whole number from 1 to 3650")
        values[name] = int(number)
    missing = [n for n in THRESHOLDS if n not in values]
    if missing:
        raise SystemExit(f"{path}: no line '- threshold <name>: <whole number>' for {', '.join(missing)}")
    return values


def split_md_row(line: str) -> list[str]:
    """Split a Markdown table row on unescaped pipe characters and unescape \\| inside cells."""
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith(r"\|"):
        inner = inner[:-1]
    return [cell.replace(r"\|", "|").strip() for cell in re.split(r"(?<!\\)\|", inner)]


def parse_sources_meta(path: str | os.PathLike = DEFAULT_SOURCES) -> dict[str, dict]:
    """Read export date and Fresh for (days) from brain/sources.md by column header name."""
    wanted = {
        "suppression list": "suppression",
        "outreach touches and replies": "touches",
    }
    meta = {
        "suppression": {"row_found": False, "export_date": None, "fresh_for_days": None, "problems": []},
        "touches": {"row_found": False, "export_date": None, "fresh_for_days": None, "problems": []},
    }
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return meta

    fact_idx = read_idx = fresh_idx = None
    seen_counts = {"suppression": 0, "touches": 0}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            fact_idx = read_idx = fresh_idx = None
            continue
        cells = split_md_row(line)
        low = [c.lower() for c in cells]
        if "fact" in low and any("fresh for" in c for c in low):
            fact_idx = low.index("fact")
            read_idx = next((i for i, c in enumerate(low) if "how skills read" in c), None)
            fresh_idx = next((i for i, c in enumerate(low) if "fresh for" in c), None)
            continue
        if fact_idx is None or all(set(c) <= set("-: ") for c in cells):
            continue
        if fact_idx >= len(cells):
            continue
        key = wanted.get(cells[fact_idx].lower())
        if not key:
            continue
        seen_counts[key] += 1
        if seen_counts[key] > 1:
            meta[key]["problems"].append(f"duplicate '{cells[fact_idx]}' row in brain/sources.md")
            continue
        read_cell = cells[read_idx] if read_idx is not None and read_idx < len(cells) else ""
        fresh_cell = cells[fresh_idx] if fresh_idx is not None and fresh_idx < len(cells) else ""
        date_match = re.search(r"dated\s+(\d{4}-\d{2}-\d{2})", read_cell)
        fresh_val = int(fresh_cell) if re.fullmatch(r"\d+", fresh_cell) else None
        meta[key] = {
            "row_found": True,
            "export_date": day(date_match.group(1)) if date_match else None,
            "fresh_for_days": fresh_val,
            "problems": [],
        }
    return meta


def load_csv(path: str | os.PathLike, expected_columns: list[str]) -> tuple[list[dict], dict]:
    info = {"path": str(path), "exists": False, "readable": False, "missing_columns": [], "problems": []}
    p = pathlib.Path(path)
    if not p.is_file():
        return [], info
    info["exists"] = True
    try:
        with p.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = reader.fieldnames or []
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        info["problems"].append(f"unreadable CSV: {type(exc).__name__}")
        return [], info
    missing = [c for c in expected_columns if c not in header]
    if missing:
        info["missing_columns"] = missing
        info["problems"].append(f"missing columns: {', '.join(missing)}")
        return [], info
    info["readable"] = True
    return rows, info


def validate_suppression_rows(rows: list[dict]) -> list[str]:
    """Catch unmatchable scopes, missing identifiers, or non-canonical reasons so suppression never fails open."""
    problems: list[str] = []
    for idx, row in enumerate(rows, start=2):
        sid = (row.get("suppression_id") or "").strip() or f"row {idx}"
        scope = (row.get("scope") or "").strip().lower()
        r_email = norm_email(row.get("email"))
        r_li = norm_linkedin(row.get("linkedin_url"))
        r_dom = norm_domain(row.get("company_domain"))
        reason = (row.get("reason") or "").strip().lower()
        if scope not in ALLOWED_SCOPES:
            problems.append(f"{sid}: invalid scope {row.get('scope')!r}")
        elif scope == "person" and not (r_email or r_li):
            problems.append(f"{sid}: person-scope row has neither email nor linkedin_url")
        elif scope == "company" and not r_dom:
            problems.append(f"{sid}: company-scope row has no company_domain")
        if reason not in ALLOWED_SUPPRESSION_REASONS:
            problems.append(f"{sid}: unrecognized reason {row.get('reason')!r}")
    return problems


def validate_touch_rows(rows: list[dict]) -> list[str]:
    """Catch non-canonical reply_class values so misspelled opt-outs never fail open."""
    problems: list[str] = []
    for idx, row in enumerate(rows, start=2):
        tid = (row.get("touch_id") or "").strip() or f"row {idx}"
        cls = (row.get("reply_class") or "").strip().lower()
        if cls not in ALLOWED_REPLY_CLASSES:
            problems.append(f"{tid}: unrecognized reply_class {row.get('reply_class')!r}")
    return problems


def build_coverage(name: str, csv_info: dict, source_meta: dict, today: datetime.date,
                   override_date: datetime.date | None = None, row_problems: list[str] | None = None) -> dict:
    export_date = override_date or source_meta.get("export_date")
    fresh_for = source_meta.get("fresh_for_days")
    age_days = (today - export_date).days if export_date else None
    stale = False
    reasons = []
    problems = list(csv_info["problems"]) + list(source_meta.get("problems", [])) + list(row_problems or [])
    if not csv_info["exists"]:
        reasons.append("missing")
    elif not csv_info["readable"]:
        reasons.append("unreadable")
    if not source_meta.get("row_found") and override_date is None:
        reasons.append("unmapped in brain/sources.md")
    if source_meta.get("problems"):
        reasons.extend(source_meta["problems"])
    if row_problems:
        reasons.append(f"{len(row_problems)} malformed row(s)")
    if export_date is None:
        reasons.append("no export date")
    if fresh_for is None:
        reasons.append("no freshness limit")
    if age_days is not None and fresh_for is not None:
        if age_days > fresh_for:
            stale = True
            reasons.append(f"stale ({age_days} days old, limit {fresh_for})")
        elif age_days < 0:
            stale = True
            reasons.append(f"export date {export_date.isoformat()} is after run date {today.isoformat()}")
    fresh = (
        csv_info["readable"]
        and export_date is not None
        and fresh_for is not None
        and not stale
        and not reasons
    )
    return {
        "file": name,
        "path": csv_info["path"],
        "exists": csv_info["exists"],
        "readable": csv_info["readable"],
        "export_date": export_date.isoformat() if export_date else None,
        "age_days": age_days,
        "fresh_for_days": fresh_for,
        "fresh": fresh,
        "stale": stale,
        "reasons": reasons,
        "problems": problems,
    }


def coverage_gap_text(cov_sup: dict, cov_tch: dict) -> str | None:
    parts = []
    for cov in (cov_sup, cov_tch):
        if not cov["fresh"]:
            if not cov["exists"]:
                parts.append(f"{cov['file']} missing")
            elif not cov["readable"]:
                parts.append(f"{cov['file']} unreadable")
            elif cov["stale"] and cov["export_date"]:
                parts.append(f"{cov['file']} stale (dated {cov['export_date']}, {cov['age_days']} days old)")
            else:
                parts.append(f"{cov['file']} ({', '.join(cov['reasons'])})")
    if not parts:
        return None
    return "suppression not checked: " + "; ".join(parts)


def check_person(person: dict, sup_rows: list[dict], touch_rows: list[dict],
                 today: datetime.date, limits: dict[str, int],
                 cov_sup: dict, cov_tch: dict) -> dict:
    p_email = norm_email(person.get("email"))
    p_li = norm_linkedin(person.get("linkedin_url"))
    p_cid = as_text(person.get("contact_id")).strip()
    p_doms = person_domains(person)
    p_dom = p_doms[0] if p_doms else ""
    has_identifier = bool(p_email or p_li or p_cid)
    # suppression.csv has no contact ID, so a person given by ID is matched through the email and URL on their touches.
    emails, urls = {p_email} - {""}, {p_li} - {""}
    if p_cid:
        # An old touch can carry a former employer's domain, so use it only when no current domain was given.
        need_domain = not p_doms
        for row in touch_rows:
            if (row.get("contact_id") or "").strip() == p_cid:
                emails |= {norm_email(row.get("email"))} - {""}
                urls |= {norm_linkedin(row.get("linkedin_url"))} - {""}
                if need_domain:
                    p_doms = list(dict.fromkeys(p_doms + person_domains(row)))

    blocking_rows = []
    expired_rows = []
    rule_ids: list[str] = []
    gaps: list[str] = []
    active_person_optout = False
    has_date_anomaly = False
    missing_domain_gap = bool(person.get("_missing_domain_gap"))
    if missing_domain_gap:
        gaps.append("no email or company domain in proposal row; company suppression could not be checked")

    def add_rule(rid: str) -> None:
        if rid not in rule_ids:
            rule_ids.append(rid)

    # 1. Check suppression.csv
    for row in sup_rows:
        scope = (row.get("scope") or "").strip().lower()
        r_email = norm_email(row.get("email"))
        r_li = norm_linkedin(row.get("linkedin_url"))
        r_dom = norm_domain(row.get("company_domain"))
        reason = (row.get("reason") or "").strip().lower()
        exp_raw = (row.get("expires_at") or "").strip()
        exp_date = day(exp_raw) if exp_raw else None
        sid = (row.get("suppression_id") or "").strip()

        matched_rule = None
        if scope == "person":
            if r_email in emails or r_li in urls:
                matched_rule = "touch-suppress-person"
        elif scope == "company":
            if r_dom and r_dom in p_doms:
                matched_rule = "touch-suppress-company"
        if not matched_rule:
            continue

        unrecognized_reason = reason not in ALLOWED_SUPPRESSION_REASONS
        optout_reason = reason == "opt-out" or is_optout_like(reason)

        if optout_reason or unrecognized_reason:
            if unrecognized_reason:
                gaps.append(f"{sid}: unrecognized suppression reason {row.get('reason')!r}; treated as non-expiring block")
            rids = [matched_rule, "touch-optout-all-channels"] if optout_reason else [matched_rule]
            entry = {
                "source": "suppression.csv",
                "row_id": sid,
                "scope": scope,
                "reason": reason,
                "rule_ids": rids,
                "recorded_at": (row.get("recorded_at") or "").strip(),
                "expires_at": exp_raw,
                "ignored_expiry": exp_raw if (optout_reason and exp_raw) else None,
            }
            blocking_rows.append(entry)
            for rid in rids:
                add_rule(rid)
            if scope == "person" and optout_reason:
                active_person_optout = True
        else:
            if exp_date is not None and exp_date <= today:
                expired_rows.append({
                    "source": "suppression.csv",
                    "row_id": sid,
                    "scope": scope,
                    "reason": reason,
                    "rule_id": "touch-expiry",
                    "expires_at": exp_raw,
                })
            else:
                entry = {
                    "source": "suppression.csv",
                    "row_id": sid,
                    "scope": scope,
                    "reason": reason,
                    "rule_ids": [matched_rule],
                    "recorded_at": (row.get("recorded_at") or "").strip(),
                    "expires_at": exp_raw,
                    "ignored_expiry": None,
                }
                if exp_raw and exp_date is None:
                    gaps.append(f"{sid}: invalid expires_at {exp_raw!r}; treated as active")
                blocking_rows.append(entry)
                add_rule(matched_rule)

    # 2. Check touches.csv
    matched_touches = []
    colleague_touches = []
    optout_touches = []

    for row in touch_rows:
        t_email = norm_email(row.get("email"))
        t_li = norm_linkedin(row.get("linkedin_url"))
        t_cid = (row.get("contact_id") or "").strip()
        t_dom = norm_domain(row.get("company_domain"))
        tid = (row.get("touch_id") or "").strip()

        person_match = (
            t_email in emails
            or t_li in urls
            or (p_cid and t_cid and p_cid == t_cid)
        )
        if person_match:
            matched_touches.append(row)
            rcls = (row.get("reply_class") or "").strip().lower()
            if rcls == "opt-out" or is_optout_like(rcls):
                if rcls != "opt-out":
                    gaps.append(f"{tid}: non-canonical reply_class {row.get('reply_class')!r}; treated as opt-out")
                optout_touches.append(row)
                blocking_rows.append({
                    "source": "touches.csv",
                    "row_id": tid,
                    "scope": "person",
                    "reason": "opt-out",
                    "rule_ids": ["touch-optout-all-channels"],
                    "recorded_at": (row.get("replied_at") or "").strip() or (row.get("sent_at") or "").strip(),
                    "expires_at": "",
                    "ignored_expiry": None,
                })
                add_rule("touch-optout-all-channels")
            elif rcls not in ALLOWED_REPLY_CLASSES:
                gaps.append(f"{tid}: unrecognized reply_class {row.get('reply_class')!r}")
        elif t_dom and t_dom in p_doms:
            colleague_touches.append({
                "touch_id": tid,
                "email": (row.get("email") or "").strip(),
                "sent_at": (row.get("sent_at") or "").strip(),
                "channel": (row.get("channel") or "").strip(),
                "direction": (row.get("direction") or "").strip(),
                "reply_class": (row.get("reply_class") or "").strip(),
            })

    # 3. Proposed missing suppression rows for opt-out touches
    proposed_suppression_rows = []
    if optout_touches and not active_person_optout:
        for trow in optout_touches:
            t_email = norm_email(trow.get("email"))
            t_li = norm_linkedin(trow.get("linkedin_url"))
            already = False
            for srow in sup_rows:
                s_reason = (srow.get("reason") or "").strip().lower()
                if (srow.get("scope") or "").strip().lower() == "person" and (s_reason == "opt-out" or is_optout_like(s_reason)):
                    if (t_email and norm_email(srow.get("email")) == t_email) or (t_li and norm_linkedin(srow.get("linkedin_url")) == t_li):
                        already = True
                        break
            if already:
                continue
            prop_email = (trow.get("email") or "").strip() or as_text(person.get("email")).strip()
            prop_li = (trow.get("linkedin_url") or "").strip() or as_text(person.get("linkedin_url")).strip()
            prop_dom = (trow.get("company_domain") or "").strip() or p_dom
            tid = (trow.get("touch_id") or "").strip()
            if not prop_email and not prop_li:
                gaps.append(
                    f"opt-out touch {tid} has no email or LinkedIn URL on the touch or input person; supply one before adding a suppression row"
                )
            else:
                proposed_suppression_rows.append({
                    "scope": "person",
                    "email": prop_email,
                    "linkedin_url": prop_li,
                    "company_domain": prop_dom,
                    "reason": "opt-out",
                    "recorded_at": (trow.get("replied_at") or "").strip() or (trow.get("sent_at") or "").strip(),
                    "expires_at": "",
                    "source": tid,
                    "rule_id": "touch-optout-all-channels",
                })

    # 4. Recent-touch check
    recent_days = limits["recent-touch-days"]
    dated_touches = []
    for row in matched_touches:
        sd = day(row.get("sent_at"))
        if sd is None:
            has_date_anomaly = True
            gaps.append(f"{row.get('touch_id', '?')}: invalid sent_at {row.get('sent_at')!r}")
            continue
        dated_touches.append((sd, row))
    dated_touches.sort(key=lambda pair: (pair[0], pair[1].get("touch_id", "")), reverse=True)

    last_touch = None
    older_touches = []
    recent_hold = False
    if dated_touches:
        newest_date, newest = dated_touches[0]
        age = (today - newest_date).days
        last_touch = {
            "touch_id": (newest.get("touch_id") or "").strip(),
            "sent_at": newest_date.isoformat(),
            "age_days": age,
            "channel": (newest.get("channel") or "").strip(),
            "direction": (newest.get("direction") or "").strip(),
            "sender": (newest.get("sender") or "").strip(),
            "delivery_status": (newest.get("delivery_status") or "").strip(),
            "replied_at": (newest.get("replied_at") or "").strip(),
            "reply_class": (newest.get("reply_class") or "").strip(),
        }
        if age < 0:
            has_date_anomaly = True
            gaps.append(f"{last_touch['touch_id']}: sent_at {newest_date.isoformat()} is after run date {today.isoformat()}")
        elif 0 <= age <= recent_days:
            recent_hold = True
        else:
            older_touches.append(last_touch)
        for sd, r in dated_touches[1:]:
            t_age = (today - sd).days
            entry = {
                "touch_id": (r.get("touch_id") or "").strip(),
                "sent_at": sd.isoformat(),
                "age_days": t_age,
                "channel": (r.get("channel") or "").strip(),
                "direction": (r.get("direction") or "").strip(),
                "sender": (r.get("sender") or "").strip(),
                "delivery_status": (r.get("delivery_status") or "").strip(),
                "replied_at": (r.get("replied_at") or "").strip(),
                "reply_class": (r.get("reply_class") or "").strip(),
            }
            if t_age < 0:
                has_date_anomaly = True
                gaps.append(f"{entry['touch_id']}: sent_at {sd.isoformat()} is after run date {today.isoformat()}")
            else:
                older_touches.append(entry)

    # 5. Status precedence (brain/touch-rules.md): blocked > unknown > hold > clear
    coverage_ok = cov_sup["fresh"] and cov_tch["fresh"]
    cov_gap = coverage_gap_text(cov_sup, cov_tch)
    if not has_identifier:
        gaps.append("nothing to match on: no email, no LinkedIn URL, and no contact ID")
    if not coverage_ok:
        add_rule("touch-coverage")

    if blocking_rows:
        status = "blocked"
    elif not coverage_ok or not has_identifier or has_date_anomaly or missing_domain_gap:
        status = "unknown"
    elif recent_hold:
        status = "hold"
        add_rule("touch-recent")
    else:
        status = "clear"

    return {
        "id": as_text(person.get("id") or person.get("candidate_id") or person.get("contact_id")).strip(),
        "name": as_text(person.get("name")).strip(),
        "email": as_text(person.get("email")).strip(),
        "linkedin_url": as_text(person.get("linkedin_url")).strip(),
        "contact_id": p_cid,
        "company_domain": p_dom,
        "domains_checked": p_doms,
        "channel": as_text(person.get("channel")).strip(),
        "source": as_text(person.get("source")).strip(),
        "status": status,
        "suppressed": bool(blocking_rows),
        "rule_ids": rule_ids,
        "blocking_rows": blocking_rows,
        "expired_rows": expired_rows,
        "last_touch": last_touch,
        "older_touches": older_touches,
        "colleague_touches": colleague_touches,
        "proposed_suppression_rows": proposed_suppression_rows,
        "coverage_gap": cov_gap,
        "gaps": gaps,
    }


def load_candidates(path: str | os.PathLike) -> list[dict]:
    people = []
    with pathlib.Path(path).open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            name = " ".join(p for p in ((row.get("first_name") or "").strip(), (row.get("last_name") or "").strip()) if p)
            people.append({
                "id": (row.get("candidate_id") or "").strip(),
                "name": name,
                "email": (row.get("email") or "").strip(),
                "linkedin_url": (row.get("linkedin_url") or "").strip(),
                "contact_id": "",
                "company_domain": (row.get("company_domain") or "").strip(),
                "channel": "",
                "source": f"{path} {(row.get('candidate_id') or '').strip()}".strip(),
            })
    return people


def load_proposal(path: str | os.PathLike) -> list[dict]:
    """Parse contact `create record` rows from a brain/proposals/*.md table by header column name."""
    people = []
    text = pathlib.Path(path).read_text(encoding="utf-8-sig")
    obj_idx = rec_idx = field_idx = new_idx = None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            obj_idx = rec_idx = field_idx = new_idx = None
            continue
        cells = split_md_row(line)
        low = [c.lower() for c in cells]
        if {"object", "record id", "field", "new value"} <= set(low):
            obj_idx = low.index("object")
            rec_idx = low.index("record id")
            field_idx = low.index("field")
            new_idx = low.index("new value")
            continue
        if obj_idx is None or all(set(c) <= set("-: ") for c in cells):
            continue
        if max(obj_idx, rec_idx, field_idx, new_idx) >= len(cells):
            continue
        obj, rec_id, field, new_val = cells[obj_idx].lower(), cells[rec_idx], cells[field_idx].lower(), cells[new_idx]
        if obj != "contact" or field != "create record":
            continue
        email_m = EMAIL_RE.search(new_val)
        li_m = LINKEDIN_RE.search(new_val)
        email = email_m.group(0) if email_m else ""
        linkedin_url = li_m.group(0).rstrip(".,;") if li_m else ""
        parts = [p.strip() for p in new_val.split(",") if p.strip()]
        name = parts[0] if parts else rec_id
        # Strip email and LinkedIn matches before domain extraction so linkedin.com never shadows the company domain.
        cleaned = EMAIL_RE.sub(" ", LINKEDIN_RE.sub(" ", new_val))
        found_domains = []
        for dom_m in DOMAIN_RE.findall(cleaned):
            nd = norm_domain(dom_m)
            if nd and "linkedin" not in nd and nd not in found_domains:
                found_domains.append(nd)
        dom = found_domains[0] if found_domains else (email.split("@", 1)[1] if email and "@" in email else "")
        extra_domains = found_domains[1:] if len(found_domains) > 1 else []
        people.append({
            "id": rec_id,
            "name": name,
            "email": email,
            "linkedin_url": linkedin_url,
            "contact_id": "",
            "company_domain": dom,
            "extra_domains": extra_domains,
            "channel": "",
            "source": f"{path} {rec_id}",
            "_missing_domain_gap": not email and not found_domains,
        })
    if not people and "create record" in text.lower() and "contact" in text.lower():
        raise ValueError(f"{path}: found 'create record' text but parsed zero contact rows; check table headers (Object, Record ID, Field, New value)")
    return people


def evaluate(people: list[dict], today: datetime.date,
             suppression_path: str | os.PathLike = DEFAULT_SUPPRESSION,
             touches_path: str | os.PathLike = DEFAULT_TOUCHES,
             rules_path: str | os.PathLike = DEFAULT_RULES,
             sources_path: str | os.PathLike = DEFAULT_SOURCES,
             suppression_date: datetime.date | None = None,
             touches_date: datetime.date | None = None) -> dict:
    limits = thresholds(rules_path)
    smeta = parse_sources_meta(sources_path)
    sup_rows, sup_info = load_csv(suppression_path, SUPPRESSION_COLUMNS)
    tch_rows, tch_info = load_csv(touches_path, TOUCHES_COLUMNS)
    sup_problems = validate_suppression_rows(sup_rows) if sup_info["readable"] else []
    tch_problems = validate_touch_rows(tch_rows) if tch_info["readable"] else []
    cov_sup = build_coverage("suppression.csv", sup_info, smeta["suppression"], today, suppression_date, sup_problems)
    cov_tch = build_coverage("touches.csv", tch_info, smeta["touches"], today, touches_date, tch_problems)
    results = [
        check_person(p, sup_rows, tch_rows, today, limits, cov_sup, cov_tch)
        for p in people
    ]
    return {
        "today": today.isoformat(),
        "thresholds": limits,
        "coverage": {
            "suppression": cov_sup,
            "touches": cov_tch,
            "all_fresh": cov_sup["fresh"] and cov_tch["fresh"],
            "coverage_gap": coverage_gap_text(cov_sup, cov_tch),
        },
        "people": results,
    }


def self_test() -> int:
    sup_csv = [
        SUPPRESSION_COLUMNS,
        ["S01", "company", "", "", "wingtipsupply.example", "customer", "2026-08-04", "", "crm"],
        ["S02", "person", "Maya.Brooks@FabrikamTools.example", "https://www.linkedin.example/in/example-maya-brooks/", "fabrikamtools.example", "opt-out", "2026-07-16", "2026-08-01", "T01"],
        ["S03", "person", "sofia.marin@proseware.example", "", "proseware.example", "owner-hold", "2026-06-01", "2026-09-15", "owner request"],
        ["S04", "person", "alex.kim@lucernepublishing.example", "", "lucernepublishing.example", "opt-out", "2026-08-30", "", "email reply"],
    ]
    tch_csv = [
        TOUCHES_COLUMNS,
        ["T01", "", "", "fabrikamtools.example", "maya.brooks@fabrikamtools.example", "linkedin.example/in/example-maya-brooks", "email", "outbound", "first-gtm-hire", "", "2026-07-14", "delivered", "2026-07-16", "opt-out", "", "jordan.blake", "sequencer"],
        ["T02", "", "", "litwarehealth.example", "rui.santos@litwarehealth.example", "linkedin.example/in/example-rui-santos", "email", "outbound", "first-gtm-hire", "", "2026-09-18", "delivered", "", "", "", "jordan.blake", "sequencer"],
        ["T03", "", "", "litwarehealth.example", "lena.fox@litwarehealth.example", "linkedin.example/in/example-lena-fox", "linkedin", "outbound", "first-gtm-hire", "", "2026-07-01", "sent", "", "", "", "rina.cho", "manual"],
        ["T04", "", "", "tailspinair.example", "ken.adler@tailspinair.example", "linkedin.example/in/example-ken-adler", "email", "outbound", "first-gtm-hire", "", "2026-09-14", "delivered", "2026-09-17", "opt-out", "", "jordan.blake", "sequencer"],
        ["T05", "X501", "", "adventureworks.example", "", "", "phone", "outbound", "first-gtm-hire", "", "2026-09-20", "delivered", "2026-09-20", "opt-out", "", "rina.cho", "manual"],
        ["T06", "", "", "futurecorp.example", "fut@futurecorp.example", "", "email", "outbound", "first-gtm-hire", "", "2026-10-10", "sent", "", "", "", "jordan.blake", "sequencer"],
    ]
    sources_md = (
        "| Fact | Truth lives in | Owner | How skills read it | Fresh for (days) | Last checked |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| Outreach touches and replies | Sending tool | Sales lead | `brain/crm-export/touches.csv`, export dated 2026-09-28 | 7 | 2026-09-28 |\n"
        "| Suppression list | Sending tool | Sales lead | `brain/crm-export/suppression.csv`, export dated 2026-09-28 | 7 | 2026-09-28 |\n"
    )
    rules_md = "## Thresholds\n\n- threshold recent-touch-days: 30\n"

    checks = []
    with tempfile.TemporaryDirectory() as tmp:
        base = pathlib.Path(tmp)
        sup_p = base / "suppression.csv"
        tch_p = base / "touches.csv"
        src_p = base / "sources.md"
        rul_p = base / "touch-rules.md"
        # Write suppression.csv with UTF-8 BOM to prove BOM exports parse cleanly
        with sup_p.open("w", newline="", encoding="utf-8-sig") as fh:
            csv.writer(fh).writerows(sup_csv)
        with tch_p.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(tch_csv)
        src_p.write_text(sources_md, encoding="utf-8")
        rul_p.write_text(rules_md, encoding="utf-8")

        people = [
            {"id": "1", "name": "Maya Brooks", "email": "MAYA.BROOKS@fabrikamtools.example"},
            {"id": "2", "name": "Ezra Quinn", "email": "ezra.quinn@fabrikamtools.example"},
            {"id": "3", "name": "Wingtip Rep", "email": "rep@www.wingtipsupply.example"},
            {"id": "4", "name": "Sofia Marin", "email": "sofia.marin@proseware.example"},
            {"id": "5", "name": "Rui Santos", "email": "rui.santos@litwarehealth.example"},
            {"id": "6", "name": "Lena Fox", "email": "lena.fox@litwarehealth.example"},
            {"id": "7", "name": "Ken Adler", "email": "ken.adler@tailspinair.example"},
            {"id": "8", "name": "Pat NoEmail", "contact_id": "X501", "company_domain": "adventureworks.example"},
            {"id": "9", "name": "Pat WithEmail", "contact_id": "X501", "email": "pat@adventureworks.example"},
            {"id": "10", "name": "Maya Brooks", "email": "other.maya@clean.example"},
            {"id": "11", "name": "No IDs"},
            {"id": "12", "name": "Sub Rep", "company_domain": "subsidiary.example", "email": "sub@wingtipsupply.example"},
            {"id": "13", "name": "Future Touch", "email": "fut@futurecorp.example"},
            {"id": "14", "name": "Int ID", "contact_id": 501, "email": "int@clean.example"},
        ]
        res = evaluate(people, datetime.date(2026, 10, 2), sup_p, tch_p, rul_p, src_p)
        by_id = {p["id"]: p for p in res["people"]}
        checks += [
            (by_id["1"]["status"], "blocked"),
            (by_id["1"]["blocking_rows"][0]["ignored_expiry"], "2026-08-01"),
            (by_id["1"]["proposed_suppression_rows"], []),
            (by_id["2"]["status"], "clear"),
            (len(by_id["2"]["colleague_touches"]), 1),
            (by_id["3"]["status"], "blocked"),
            ("touch-suppress-company" in by_id["3"]["rule_ids"], True),
            (by_id["4"]["status"], "clear"),
            (len(by_id["4"]["expired_rows"]), 1),
            (by_id["5"]["status"], "hold"),
            ("touch-recent" in by_id["5"]["rule_ids"], True),
            (by_id["6"]["status"], "clear"),
            (len(by_id["6"]["older_touches"]), 1),
            (by_id["7"]["status"], "blocked"),
            (len(by_id["7"]["proposed_suppression_rows"]), 1),
            (by_id["7"]["proposed_suppression_rows"][0]["source"], "T04"),
            (by_id["8"]["status"], "blocked"),
            (by_id["8"]["proposed_suppression_rows"], []),
            (any("T05" in g for g in by_id["8"]["gaps"]), True),
            (by_id["9"]["status"], "blocked"),
            (by_id["9"]["proposed_suppression_rows"][0]["email"], "pat@adventureworks.example"),
            (by_id["10"]["status"], "clear"),
            (by_id["11"]["status"], "unknown"),
            # Both company_domain and email domain checked for touch-suppress-company
            (by_id["12"]["status"], "blocked"),
            ("touch-suppress-company" in by_id["12"]["rule_ids"], True),
            # Future-dated touch never returns clear
            (by_id["13"]["status"], "unknown"),
            (by_id["13"]["older_touches"], []),
            # Non-string integer contact_id handled cleanly
            (by_id["14"]["status"], "clear"),
        ]
        # Malformed scope / non-canonical opt-out spelling never fails open
        bad_sup = base / "bad_sup.csv"
        with bad_sup.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(sup_csv + [
                ["S99", "org", "", "", "other.example", "opt-out", "2026-09-01", "", "crm"],
                ["S98", "person", "typo@clean.example", "", "clean.example", "opt out", "2026-09-01", "2026-09-02", "crm"],
            ])
        bad_res = evaluate([
            {"id": "a", "email": "clean@clean.example"},
            {"id": "b", "email": "typo@clean.example"},
        ], datetime.date(2026, 10, 2), bad_sup, tch_p, rul_p, src_p)
        bad_by = {p["id"]: p for p in bad_res["people"]}
        checks += [
            (bad_res["coverage"]["suppression"]["fresh"], False),
            (bad_by["a"]["status"], "unknown"),
            (bad_by["b"]["status"], "blocked"),
            ("touch-optout-all-channels" in bad_by["b"]["rule_ids"], True),
        ]
        # Stale and missing files
        stale_res = evaluate(people[:8], datetime.date(2026, 10, 15), sup_p, tch_p, rul_p, src_p)
        stale_by = {p["id"]: p for p in stale_res["people"]}
        checks += [(stale_by["2"]["status"], "unknown"), (stale_by["7"]["status"], "blocked")]
        miss_res = evaluate(people[:8], datetime.date(2026, 10, 2), base / "none.csv", tch_p, rul_p, src_p)
        miss_by = {p["id"]: p for p in miss_res["people"]}
        checks += [(miss_by["7"]["status"], "blocked"), (miss_by["2"]["status"], "unknown")]
        # Live threshold edit
        rul_p.write_text("## Thresholds\n\n- threshold recent-touch-days: 10\n", encoding="utf-8")
        tight = evaluate([people[4]], datetime.date(2026, 10, 2), sup_p, tch_p, rul_p, src_p)
        checks.append((tight["people"][0]["status"], "clear"))
        # Proposal parsing without leading # column, escaped \|, and LinkedIn URL ahead of non-.com/.example domain
        prop_p = base / "proposal.md"
        prop_p.write_text(
            "| Object | Record ID | Field | Old value | New value | Reason |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| contact | TC01 | create record | (blank) | Alex \\| Kim, lucernepublishing.example, alex.kim@lucernepublishing.example | r |\n"
            "| contact | TC02 | create record | (blank) | Sam Lee, https://www.linkedin.com/in/sam-lee, wingtipsupply.example | r |\n"
            "| contact | TC03 | create record | (blank) | No Domain, https://www.linkedin.com/in/no-domain | r |\n",
            encoding="utf-8",
        )
        parsed = load_proposal(prop_p)
        prop_res = evaluate(parsed, datetime.date(2026, 10, 2), sup_p, tch_p, rul_p, src_p)
        pby = {p["id"]: p for p in prop_res["people"]}
        checks += [
            (len(parsed), 3),
            (parsed[0]["email"], "alex.kim@lucernepublishing.example"),
            (parsed[0]["name"], "Alex | Kim"),
            (parsed[1]["company_domain"], "wingtipsupply.example"),
            (pby["TC02"]["status"], "blocked"),
            ("touch-suppress-company" in pby["TC02"]["rule_ids"], True),
            (pby["TC03"]["status"], "unknown"),
        ]
        # Real repo rules file parses cleanly
        checks.append((thresholds(DEFAULT_RULES)["recent-touch-days"] >= 1, True))

    bad = [f"check {i}: got {got!r}, want {want!r}" for i, (got, want) in enumerate(checks) if got != want]
    print("self-test " + ("FAILED\n" + "\n".join(bad) if bad else f"passed ({len(checks)} checks)"))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--today", help="run date, YYYY-MM-DD")
    ap.add_argument("--suppression", default=str(DEFAULT_SUPPRESSION))
    ap.add_argument("--touches", default=str(DEFAULT_TOUCHES))
    ap.add_argument("--rules", default=str(DEFAULT_RULES))
    ap.add_argument("--sources", default=str(DEFAULT_SOURCES))
    ap.add_argument("--suppression-date", help="override suppression.csv export date, YYYY-MM-DD")
    ap.add_argument("--touches-date", help="override touches.csv export date, YYYY-MM-DD")
    ap.add_argument("--candidates", help="path to candidates-contacts.csv")
    ap.add_argument("--proposal", help="path to a proposal Markdown file in brain/proposals/")
    ap.add_argument("--people-json", help="path to a JSON file holding a list of person objects")
    ap.add_argument("--person", action="append", default=[], help="JSON object for one person (repeatable)")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    today = day(args.today)
    if not today:
        ap.error("--today is required and uses YYYY-MM-DD")
    sup_date = day(args.suppression_date) if args.suppression_date else None
    tch_date = day(args.touches_date) if args.touches_date else None
    if (args.suppression_date and not sup_date) or (args.touches_date and not tch_date):
        ap.error("--suppression-date and --touches-date must use YYYY-MM-DD")

    people: list[dict] = []
    try:
        if args.candidates:
            people.extend(load_candidates(args.candidates))
        if args.proposal:
            people.extend(load_proposal(args.proposal))
        if args.people_json:
            data = json.loads(pathlib.Path(args.people_json).read_text(encoding="utf-8-sig"))
            if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
                ap.error("--people-json must contain a JSON list of objects")
            people.extend(data)
        for raw in args.person:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                ap.error("--person must be a JSON object")
            people.append(obj)
    except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
        ap.error(f"invalid input: {exc}")

    if not people:
        ap.error("supply at least one person via --person, --people-json, --candidates, or --proposal")

    try:
        out = evaluate(people, today, args.suppression, args.touches, args.rules, args.sources, sup_date, tch_date)
    except ValueError as exc:
        ap.error(str(exc))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
