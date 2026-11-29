---
description: "Where each kind of fact lives, which place wins when two disagree, and how many days a copy stays fresh. Read it before you propose, audit, or quote a CRM value or any other fact a skill relies on."
---

# Sources

Where each kind of fact lives, which place wins when two disagree, and how fresh a copy must be. This is the one source-authority policy. Every skill that reads, proposes, or audits CRM data reads it before it proposes a value or a record. A skill keeps only its own safeguards and never ranks sources itself. Edit this file to change who wins. Dated evidence stays in its own files (`brain/crm-export/` snapshots, `brain/decisions/`, `brain/audits/`, `brain/provenance/`); editing this file never rewrites it. Every system, owner, and date below is invented. Replace them with your own.

## Surfaces

| Surface | Belongs here | Lives elsewhere | Authority |
| --- | --- | --- | --- |
| CRM | Deal stage, amount, owner, close date, contact records | Rules, definitions, call excerpts | Live status of accounts, contacts, and deals |
| This repo (`brain/`) | ICP, stages, plays, tiers, field rules, account history, signals, decisions, corrections | Live deal status, raw transcripts | Rules, definitions, and reviewed decisions |
| `brain/crm-export/` | A dated snapshot of CRM companies and contacts | Anything edited by hand | A copy. It holds no authority. |
| Call recorder | Full recordings and transcripts | Themes, decisions | What was said on a call |
| Enrichment vendor | Detected company and contact values | Values a person confirmed | Detected values only (see `brain/field-rules.md`) |
| Site analytics | Weekly sessions and conversions by landing page and channel | Deal status, company facts | Traffic and conversions as the analytics tool counted them |
| Answer engines | Answers an engine gave on a dated run, stored in `brain/search/panel-runs/` | Company facts | What the engine said on that date. It is never a source for a company fact. |
| Chat and email threads | Requests, approvals in progress | Any fact a skill relies on | None. A fact from chat enters the brain as a gap until it lands in a surface above. |

## Where to look

The snapshot date of `brain/crm-export/` is the read date of every value taken from it. "Fresh for" is how many days a copy stays current, counted from its read date to the date of the run. A copy older than that is stale. "Last checked" is the date someone last reviewed the row itself.

| Fact | Truth lives in | Owner | How skills read it | Fresh for (days) | Last checked |
| --- | --- | --- | --- | --- | --- |
| Deal stage, amount, and owner | CRM | Sales lead | `brain/crm-export/`, snapshot dated 2026-09-28 | 30 | 2026-09-28 |
| Company and contact records | CRM | Sales lead | `brain/crm-export/`, snapshot dated 2026-09-28 | 30 | 2026-09-28 |
| Column meanings | `brain/crm-export/README.md` | Operations | File read | no limit | 2026-09-28 |
| Detected and confirmed values | `brain/field-rules.md` | Operations | File read | no limit | 2026-09-28 |
| Who we sell to | `brain/icp.md` | Marketing lead | File read | no limit | 2026-09-21 |
| Stage definitions and handoff rules | `brain/stages.md` | Sales lead | File read | no limit | 2026-09-21 |
| Plays and draft rules | `brain/plays.md` | Marketing lead | File read | no limit | 2026-09-21 |
| Post-call rules | `brain/post-call-rules.md` | Sales lead | File read | no limit | 2026-09-21 |
| Tiers | `brain/tiers.md` | Sales lead | File read | no limit | 2026-09-21 |
| Contact retention and build rules | `brain/contact-rules.md` | Sales lead | File read | no limit | 2026-09-21 |
| Vendor account and contact candidates | Enrichment vendor | Operations | `brain/crm-export/candidates-*.csv`; a candidate is not a CRM record | 30 | 2026-09-28 |
| Outreach touches and replies | Sending tool | Sales lead | `brain/crm-export/touches.csv`, export dated 2026-09-28; a copy (`source-export-copy`); `touch-coverage` in `brain/touch-rules.md` applies when it is missing or stale | 7 | 2026-09-28 |
| Suppression list | Sending tool | Sales lead | `brain/crm-export/suppression.csv`, export dated 2026-09-28; a copy (`source-export-copy`); `touch-coverage` in `brain/touch-rules.md` applies when it is missing or stale | 7 | 2026-09-28 |
| Contact work history | Enrichment vendor | Operations | `brain/crm-export/move-evidence.csv`, each row dated by `observed_at`; `move-verified` in `brain/contact-rules.md` sets its limit | 90 | 2026-09-28 |
| Call excerpts | Call recorder | Sales lead | `brain/calls/call-notes.csv`, private copy | no limit | 2026-09-24 |
| Account history and marketing activity | `brain/accounts/` | Account owner | File read | no limit | 2026-09-24 |
| Signals on accounts | `brain/signals/` | Marketing lead | File read | no limit | 2026-09-24 |
| Decisions and verdicts | `brain/decisions/` | The person who gave the verdict | File read | no limit | 2026-09-24 |
| Follow-through records | `brain/follow-through/` | The person who gave the verdict | File read | no limit | 2026-09-24 |
| Proposed rule edits | `brain/rule-edits/` | Policy owner | File read | no limit | 2026-09-24 |
| Approved buyer questions | `brain/search/questions.md` | Marketing lead | File read; a person edits it after approving a proposal | no limit | 2026-09-28 |
| Approved company facts, except price, plan, and contract term | `brain/search/brand-facts.md` | Marketing lead | File read | no limit | 2026-09-28 |
| Approved company facts that name a price, plan, or contract term | `brain/search/brand-facts.md` | Marketing lead | File read; each fact is dated by the read date in its `Evidence` column, the same 90-day limit as competitor facts | 90 | 2026-09-28 |
| Customer proof points | `brain/proof.md` | Marketing lead | File read; use a row only when its `May publish` is `yes` | no limit | 2026-09-28 |
| Competitor facts | `brain/search/competitors.md` | Marketing lead | File read; each row is dated by its `Checked on` column | 90 | 2026-09-28 |
| Buyer reviews | Review sites | Marketing lead | `brain/search/reviews.csv`, a copy | 90 | 2026-09-28 |
| AI answers by engine | Answer engines | Marketing lead | `brain/search/panel-runs/*.csv`, each file dated by its name | 30 | 2026-09-28 |
| Site traffic and conversions | Analytics tool | Marketing lead | `brain/search/analytics-export.csv`, weekly rows | 14 | 2026-09-28 |
| Deals with source fields | CRM | Sales lead | `brain/search/deals-export.csv`, joined to `brain/crm-export/companies.csv` by domain | 30 | 2026-09-28 |

## Conflict order

When two places disagree, the first matching rule decides.

1. **`source-crm-live`:** a value read live from the CRM wins for live status: stage, amount, owner, close date. An export is a copy, not a live read; `source-export-copy` covers it.
2. **`source-brain-rules`:** this repo wins for rules, definitions, and reviewed decisions.
3. **`source-recorder`:** the call recorder wins for what was said.
4. **`source-export-copy`:** an export, a snapshot, or a value copied into a brain file is a copy. State its read date beside every value read from it. When two copies disagree, the one read later wins. When their read dates are equal or one is missing, neither wins and the field stays unresolved. An unresolved field blocks only a result that depends on which value is right: when every disagreeing value gives the same result under the rule being applied (the same tier, the same filter outcome, the same protection), that result stands, and the skill cites each value. A copy older than its "Fresh for" days is stale: state its age and ask for a fresher read. A stale copy cannot support a proposal that depends on it.
5. **`source-fix-copy`:** when a copy disagrees with its source, report the disagreement and propose an update to the copy. Keep the decision based on the source.
6. **`source-unmapped`:** a fact with no row in "Where to look" is a gap. List it under Gaps and name the row that would resolve it.

## When no source wins

When the order above picks no winner, or the only value is stale, a skill reports both values, both read dates, and the rule ID. It proposes nothing for that field until a person resolves it at the source. It never picks one value silently.

Inside one record, [`brain/field-rules.md`](field-rules.md) decides between a detected and a confirmed value. This file decides between places.
