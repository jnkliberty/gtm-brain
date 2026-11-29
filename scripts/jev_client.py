#!/usr/bin/env python3
"""Shared stdlib-only HTTP client and validators for TypeSafe System One (Jev).

Used by scripts/content_checks.py (content draft checks and label gates) and
scripts/route_skill.py (global skill routing). Keeps zero domain coupling to
brain/search/ or skills/.
"""
from __future__ import annotations

import datetime
import http.client
import json
import math
import os
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-1.13.0"
TIMEOUT_SECONDS = 20
HIGH_BAR = 0.7
LOW_BAR = 0.3
STATE_FIELDS = ("goal", "evidence", "rules", "available_actions", "previous_actions")
JEV_CATEGORIES = ("no_key", "timeout", "auth", "credit", "malformed")
CREDIT_WORDS = ("credit", "quota", "billing", "insufficient", "payment")
DISTRIBUTION_TOLERANCE = 0.02


class JevError(Exception):
    """A failed Jev call. `category` is one of JEV_CATEGORIES."""

    def __init__(self, category: str, detail: str = ""):
        super().__init__(f"{category}: {detail}" if detail else category)
        self.category = category
        self.detail = detail


def settings_from_env(env: dict[str, str]) -> dict[str, str]:
    return {
        "key": (env.get("TYPESAFE_API_KEY") or "").strip(),
        "endpoint": env.get("TYPESAFE_ENDPOINT") or DEFAULT_ENDPOINT,
        "model": env.get("TYPESAFE_DEFAULT_MODEL") or DEFAULT_MODEL,
    }


def make_state(goal, evidence, rules, available_actions, previous_actions=None) -> dict:
    """The five state fields from jev-usage.md, and only those."""
    return {
        "goal": goal,
        "evidence": evidence,
        "rules": rules,
        "available_actions": available_actions,
        "previous_actions": previous_actions or [],
    }


def noul_spec(instructions: str) -> dict:
    return {"type": "noul", "instructions": instructions}


def choice_spec(instructions: str, criteria: dict) -> dict:
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def classify_http(code: int, body_text: str) -> str:
    """Map an HTTP failure to a jev_error category."""
    if code in (401, 403):
        return "auth"
    low = body_text.lower()
    if code == 402 or any(word in low for word in CREDIT_WORDS):
        return "credit"
    if code == 429 or code >= 500:
        return "timeout"
    return "malformed"


def read_error_body(exc) -> str:
    try:
        return exc.read().decode("utf-8", errors="replace")[:300]
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return ""


def fetch(request, opener):
    """One HTTP round trip: (raw bytes, headers). Raises JevError."""
    try:
        response = opener(request, timeout=TIMEOUT_SECONDS)
        try:
            return response.read(), getattr(response, "headers", None)
        finally:
            close = getattr(response, "close", None)
            if close:
                close()
    except urllib.error.HTTPError as exc:
        raise JevError(classify_http(exc.code, read_error_body(exc)), f"HTTP {exc.code}") from None
    except (socket.timeout, TimeoutError):
        raise JevError("timeout", "request timed out") from None
    except (OSError, http.client.HTTPException):
        raise JevError("timeout", "network error") from None
    except ValueError:
        raise JevError("malformed", "bad request") from None


def header_request_id(headers):
    for name in ("x-request-id", "request-id"):
        try:
            value = headers.get(name)
        except AttributeError:
            return None
        if value:
            return str(value)
    return None


class _NoRedirect(urllib.request.BaseHandler):
    """Refuse every 3xx before urllib follows it and leaks the Bearer header."""

    handler_order = 100

    def http_response(self, request, response):
        if 300 <= response.code < 400:
            response.close()
            raise JevError("malformed", f"HTTP {response.code} redirect refused")
        return response

    https_response = http_response


_SAFE_OPENER = urllib.request.build_opener(_NoRedirect()).open


def send_once(settings: dict, body: dict, opener, user_agent: str = "gtm-brain-jev/1.0"):
    endpoint = (settings.get("endpoint") or "").strip()
    if not endpoint.lower().startswith("https://"):
        raise JevError("malformed", "endpoint must use https://")
    try:
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + settings["key"],
                "Content-Type": "application/json",
                "User-Agent": user_agent,
            },
            method="POST",
        )
    except ValueError:
        raise JevError("malformed", "bad request") from None
    raw, headers = fetch(request, opener)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, AttributeError):
        raise JevError("malformed", "response is not JSON") from None
    if not isinstance(payload, dict):
        raise JevError("malformed", "response is not an object")
    return payload, header_request_id(headers)


def post_with_retry(settings: dict, body: dict, opener, user_agent: str = "gtm-brain-jev/1.0"):
    """Send the request; retry once, and only after a timeout."""
    try:
        return send_once(settings, body, opener, user_agent=user_agent)
    except JevError as exc:
        if exc.category != "timeout":
            raise
    return send_once(settings, body, opener, user_agent=user_agent)


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def in_unit_range(value) -> bool:
    """True for a finite number from 0 to 1. Bounds come first: a huge int overflows isfinite."""
    try:
        return 0 <= value <= 1 and math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def check_distribution(options, choice, probabilities) -> None:
    """A Choice distribution covers exactly the offered options, with finite values in [0, 1] that sum to 1."""
    if not isinstance(probabilities, dict) or set(probabilities) != set(options):
        raise JevError("malformed", "probabilities do not cover exactly the offered options")
    values = list(probabilities.values())
    if not all(is_number(v) and in_unit_range(v) for v in values):
        raise JevError("malformed", "probabilities are not finite numbers from 0 to 1")
    if abs(sum(values) - 1) > DISTRIBUTION_TOLERANCE:
        raise JevError("malformed", "probabilities do not sum to 1")
    if probabilities[choice] < max(values) - 1e-6:
        raise JevError("malformed", "choice is not the most likely option")


def validate_answer(spec: dict, answer) -> dict:
    """Check one answer against its question type. Raises JevError('malformed')."""
    if not isinstance(answer, dict):
        raise JevError("malformed", "answer is not an object")
    if spec["type"] == "noul":
        value = answer.get("noul")
        if not is_number(value) or not 0 <= value <= 1:
            raise JevError("malformed", "noul is not a number from 0 to 1")
        return {"noul": float(value)}
    choice = answer.get("choice")
    if not isinstance(choice, str) or choice not in spec["criteria"]:
        raise JevError("malformed", "choice is not an offered option")
    probabilities = answer.get("probabilities")
    check_distribution(spec["criteria"], choice, probabilities)
    return {"choice": choice, "probabilities": probabilities, "confidence": answer.get("confidence")}


def read_answer(spec: dict, answer) -> dict:
    try:
        return {"value": validate_answer(spec, answer), "error": None}
    except JevError as exc:
        return {"value": None, "error": exc.category}


def ask_jev(settings: dict, state: dict, questions: dict, opener=None,
            user_agent: str = "gtm-brain-jev/1.0") -> dict:
    """One request for one snapshot. Never raises: failures land in result['error']."""
    result = {"error": None, "model": None, "usage": None, "request_id": None, "answers": {}}
    if not settings["key"]:
        result["error"] = "no_key"
        return result
    body = {"model": settings["model"], "state": state, "questions": questions}
    try:
        payload, request_id = post_with_retry(
            settings, body, opener or _SAFE_OPENER, user_agent=user_agent
        )
    except JevError as exc:
        result["error"] = exc.category
        return result
    result.update(
        model=payload.get("model"),
        usage=payload.get("usage"),
        request_id=request_id or payload.get("request_id") or payload.get("id"),
    )
    raw = payload.get("answers")
    if not isinstance(raw, dict):
        result["error"] = "malformed"
        return result
    for question_id, spec in questions.items():
        result["answers"][question_id] = read_answer(spec, raw.get(question_id))
    return result


def to_bool(probability: float):
    """Noul bands: 0.7 or more is true, 0.3 or less is false, between is null."""
    if probability >= HIGH_BAR:
        return True
    if probability <= LOW_BAR:
        return False
    return None


def distribution_of(result: dict) -> dict:
    noul, choice = {}, {}
    for question_id, answer in result["answers"].items():
        value = answer["value"]
        if value is None:
            continue
        if "noul" in value:
            noul[question_id] = value["noul"]
        else:
            choice[question_id] = value["probabilities"]
    return {"noul": noul, "choice": choice}


def inside_dir(path, root, *subparts: str) -> bool:
    """True when path (after following links and ..) sits strictly inside realpath(root)/subparts."""
    base = Path(os.path.realpath(root)).joinpath(*subparts)
    return base in Path(os.path.realpath(path)).parents


def append_log(path: Path, record: dict) -> None:
    """One JSON line per keyed run. Best effort: a failed log write warns and moves on."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"warning: could not write the Jev log ({type(exc).__name__})", file=sys.stderr)


def build_log_record(settings: dict, result: dict, **extra) -> dict:
    record = {
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "requested_model": settings["model"],
        "model": result["model"],
        "usage": result["usage"],
        "request_id": result["request_id"],
        "error": result["error"],
        "distribution": distribution_of(result),
    }
    record.update(extra)
    return record
