---
description: "The shared verdict lifecycle fields, the log of edited or rejected decisions, and the rule that turns three matching lines from three accounts into a proposed rule edit under brain/rule-edits/. Read it before deciding or when recording a human verdict."
---

# Corrections and verdicts

This file defines the shared verdict lifecycle fields and the append-only corrections log for proposals and decisions across `brain/`. `verdict-and-corrections` updates verdict fields, appends correction lines, and writes proposed rule edits under [`brain/rule-edits/`](rule-edits/).

## Verdict fields

Every proposal or decision record uses these four lifecycle fields (empty until a human verdict):

- `status`: `proposed`, `approved`, `edited`, or `rejected`. New records always start as `proposed`.
- `approved_by`: the person who gave the verdict. Empty on new records.
- `verdict_date`: the date (`YYYY-MM-DD`) of the verdict. Empty on new records.
- `verdict_reason`: the person's words explaining the verdict. Empty on new records.

Follow-through records in [`brain/follow-through/`](follow-through/) also carry an append-only `## outcome_log` section for dated, attributed human outcome reports. Signal decisions in `brain/decisions/` also carry `supersedes` (path of an earlier decision this one replaces) and `review_by` (dated next check, if any). A decision named in any file's `supersedes` is superseded and does not count toward `rule-handoff-budget`.

## Correction lines

One line per edited or rejected decision or proposal. Each line has seven fields, separated by ` | `, so no field contains that separator:

```
- <date> | <company> | decision: <decision or record path> | wrong: <what was wrong> | source: <file>: "<quoted text>", or none | applies when: <one short condition> | points at: <ID>
```

- `<company>` is the account name or stem. For non-account proposals (`brain/rule-edits/`, `brain/readbacks/`, `brain/setup/`, or `brain/search/proposals/`), write `none`; lines with company `none` never count toward the three-different-accounts rule.
- `decision:` is the path of the decision or proposal file the verdict is on, for example `brain/decisions/<date>-<company>-<signal>.md` or `brain/follow-through/<date>-<company>-<record-id>.md` (or a chat record ID in chat-only mode).
- `source:` is the line the person disputes, as a file and the exact quoted text. Write `none` when no source line is disputed.
- `applies when:` is one short condition that says when the lesson holds, for example "the signal is a hiring post with no date". Write "this account only" when the lesson is a one-off.
- `points at:` holds exactly one rule or play ID from a policy file in `brain/`: [`brain/stages.md`](stages.md), [`brain/plays.md`](plays.md), [`brain/post-call-rules.md`](post-call-rules.md), [`brain/sources.md`](sources.md), [`brain/tiers.md`](tiers.md), [`brain/field-rules.md`](field-rules.md), [`brain/contact-rules.md`](contact-rules.md), [`brain/touch-rules.md`](touch-rules.md), [`brain/call-rules.md`](call-rules.md), or [`brain/readback-rules.md`](readback-rules.md).

## Three-strike rule edits (proposal-only)

A rule edit needs three independent matching failures: three lines with the same `points at` ID, the same `applies when` condition, and three different accounts, each with its own decision or proposal file. A line whose `applies when` is "this account only" never counts. Before proposing, check existing files in `brain/rule-edits/` for the same `rule_id` and `condition`, and count only lines dated after the latest matching proposal so old lines do not re-fire forever. When three lines qualify, `verdict-and-corrections` creates one new proposal file under `brain/rule-edits/<YYYY-MM-DD>-<rule-id>-<condition-slug>.md` (with `status: proposed` and empty verdict fields), starting with the line `Proposed rule edit: <ID>` and citing the three lines and their record paths. No skill edits a policy file directly; a person reviews and applies the approved edit by hand.

## Lines
