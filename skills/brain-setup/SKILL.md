---
name: brain-setup
description: "Use when a team adopts this brain and needs its own ICP, stages, plays, and source map in place of the invented examples. Interviews the team one file at a time, then writes proposed brain/icp.md, brain/stages.md, brain/plays.md, and brain/sources.md drafts into brain/setup/ for a person to approve and apply. Also use to redo one of those files when the team's process changes."
license: MIT
---

# Brain setup

Replaces the invented examples in the four core policy files by proposing the team's own policy drafts under `brain/setup/`. The skill owns the interview and proposal record. The team owns every value and applies approved drafts to `brain/` by hand.

## The team's words

**The team's words** is the leading word. Every value in a proposed file restates an answer the person gave in this interview.

- An **answer** is what the person said, recorded word for word under its question ID.
- `keep` is a valid answer: that part of the current file stays as written.
- An **unanswered** question is a gap, including one the person declines or leaves open: record it as `unanswered`. The proposed file holds `GAP: <question ID>` where the value would go. An example value never fills a gap.
- A value from anywhere else (the example files, a website, a guess) is not the team's words.

## Schema-driven preservation

Before drafting any file, read the current version of that file in `brain/` and preserve every existing YAML `description:` header, section heading, fixed rule ID, and required table row from the current file:

- `brain/icp.md`: keep one line per in or out criterion and the target range as two numbers.
- `brain/stages.md`: keep the four handoff rule IDs in order (`rule-skip`, `rule-route-to-owner`, `rule-act-now`, `rule-nurture`), `rule-handoff-contract`, and `rule-handoff-budget`. `rule-act-now` keeps its three core conditions (`relevanceVerdict` is `relevant`, trigger match in `brain/plays.md`, budget room); the team sets stage names (`q-stages`), sales-owned stages (`q-sales-owned`), signal strength/timing (`q-act-now`), and the weekly budget number (`q-budget`).
- `brain/plays.md`: keep each play as a `##` lowercase-hyphenated ID heading with **Trigger**, **Angle**, and **Offer** bullets, most important first, and preserve every draft rule ID currently defined in `brain/plays.md` (`draft-length`, `draft-unique-fact`, `draft-ask`, `draft-public-only`, `draft-plain`, `draft-recipient`).
- `brain/sources.md`: keep the `Surfaces`, `Where to look`, and `Conflict order` sections, all six conflict rule IDs in order, and **every existing row** in `Where to look` (CRM, touches, suppression, move evidence, call notes, post-call rules, readbacks, and search rows). The team sets systems, owners, export dates, and freshness limits; any row the team does not change stays as written (`keep`).
- `q-brand-facts` fills no row in `brain/sources.md`. Record its answer word for word under Answers and list `brain/search/brand-facts.md` among the follow-ups.

Always list the remaining domain policy files under Follow-ups when a full setup runs so the team knows which extra policy files still hold starter examples: `brain/tiers.md`, `brain/field-rules.md`, `brain/contact-rules.md`, `brain/touch-rules.md`, `brain/call-rules.md`, `brain/post-call-rules.md`, `brain/readback-rules.md`, `brain/runbook.md`, `brain/voice.md`, `brain/search/writing-rules.md`, and `brain/search/question-rules.md`.

## Questions

Ask one question at a time. When it helps, show what the current file says as an example.

**`brain/icp.md`**
- `q-icp-in`: Which companies do you sell to? Segment, size range, industry, and anything about their team or tools.
- `q-icp-out`: Which companies fail the cut, even when they look close?
- `q-icp-range`: How many accounts can your team actually work? Give a low and a high number.

**`brain/stages.md`**
- `q-stages`: List your lifecycle stages in order. For each one: who owns it, marketing or sales, and what moves an account into it.
- `q-sales-owned`: Which stages mean sales already owns the account?
- `q-act-now`: When should marketing hand an account to sales right away? Name the signal strength and timing you need.
- `q-budget`: How many new accounts can sales take from marketing in a week?

**`brain/plays.md`**
- `q-plays`: List your plays, most important first. For each one: what triggers it, the angle, and the offer in the words you would send.
- `q-draft-rules`: For each draft rule in the current file, keep it or say what to change.

**`brain/sources.md`**
- `q-systems`: Which CRM, call recorder, enrichment vendor, and chat tool do you use?
- `q-owners`: For each row in "Where to look", where does the truth live, and who owns it?
- `q-export`: How do skills read your CRM: an export in the `brain/crm-export/README.md` format? On what date was it taken?
- `q-fresh`: For each row in "Where to look" with a day count under "Fresh for", how many days can a copy age before skills stop proposing from it? `keep` keeps the number shown.
- `q-search-data`: Which tool produces your site analytics export, and which CRM fields hold a deal's first-touch source and the source the buyer reported? On what date was each export taken?
- `q-engines`: Which AI answer engines do you check, and do you collect their answers by API, tracker export, or pasted text? Name the environment variables that hold your keys. Never give a key value.
- `q-brand-facts`: Which facts about your company may an AI answer repeat as true? Give each fact with the public page that states it.

## Steps

1. **Read.** Read the four target policy files and `brain/corrections.md`. When the person asks to redo one file, start a new record at `brain/setup/<today's date>-<that file's name without .md>.md` that lists only that file, with no heading for the other three. Otherwise, when an earlier record still lists a file as `not started` or `proposed`, continue that record. Otherwise, start a new record at `brain/setup/<today's date>-setup.md` that lists all four files. Use the format below. A setup record is never overwritten: when the name is taken, stop and tell the person. The step is done when the record lists each file in scope with its status.
2. **Interview one file.** Take the next file in the record that is `not started` or `proposed`, in the order icp, stages, plays, sources. Approved and rejected files are done. A `proposed` file already has its answers: go to step 3 and show the proposal again. Otherwise ask its questions and record each answer. The step is done when every question for that file has an answer, `keep`, or `unanswered`.
3. **Propose that file.** Write the full proposed text under the file's heading in the record, with `status: proposed`, preserving every fixed heading, rule ID, and table row read from the current file. In `brain/sources.md`, a row the person answered gets today's date under "Last checked". Under the proposal, list follow-ups: each line in another `brain/` file or skill that names a stage, play ID, or system the proposal removes or renames, each line of `brain/corrections.md` that points at a removed ID, any ICP line in `brain/accounts/` to recheck when `brain/icp.md` changes, and (on full setup) the remaining starter policy files to review next. Show the person the proposed text and the follow-ups. The step is done when every value restates an answer, comes from a kept part, is a fixed item, or is a `GAP:` line.
4. **Record approval status (proposal-only).** When the person says yes to a proposed file's exact text, set that section's status in the setup record to `approved <YYYY-MM-DD>` and tell the person the exact target path to copy the approved text into by hand. Never overwrite `brain/icp.md`, `brain/stages.md`, `brain/plays.md`, or `brain/sources.md` directly. When they give a change, record it as a new answer and return to step 3. When they say no, set `rejected <YYYY-MM-DD>` and leave the target file untouched. Then return to step 2 for the next file.

## Write boundary

This skill writes ONLY new or updated proposal records under `brain/setup/`. It never writes to `brain/icp.md`, `brain/stages.md`, `brain/plays.md`, `brain/sources.md`, or any other active policy file. A person copies approved text into the active policy files and makes follow-up edits by hand. Sample records (the Northwind account, its signal, the CRM export) stay until the person replaces them.

## Setup record format

For the next steps after the policy interview, see the [team setup guide](../../docs/team-setup.md).

```markdown
---
started_at: <YYYY-MM-DD>
---

## Answers
- q-icp-in: "<answer, word for word>"
- q-icp-out: keep
- q-icp-range: unanswered

## brain/icp.md
status: not started | proposed | approved <YYYY-MM-DD> | rejected <YYYY-MM-DD>

<the full proposed file>

Follow-ups:
- <file>:<line> names "<old value>", which this proposal removes or renames

## brain/stages.md
status: not started
```
