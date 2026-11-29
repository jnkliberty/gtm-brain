---
description: "Format for post-call Follow-through proposal records stored under brain/follow-through/, separate from signal decisions in brain/decisions/."
---

# Follow-through records

Post-call proposals created by `follow-through` live here, separate from signal decisions in [`brain/decisions/`](../decisions/). Signal matching, supersession, and `rule-handoff-budget` never read this folder.

File name: `<YYYY-MM-DD>-<company>-<record-id>.md`. A record is never overwritten; a revision writes a new file with `supersedes` pointing to an earlier Follow-through record.

```yaml
---
record_type: follow-through
account: <known stem or supplied label>
record_id: <generated local ID>
call_id: <supplied ID or blank>
exit: <Ready|Held|Blocked|Stopped>
status: proposed
supersedes:
approved_by:
verdict_reason:
verdict_date:
---
```

Sections, in order: `Recap`, `Action table`, `Customer draft (DRAFT, not sent)`, `Evidence`, `Repair notes`, `outcome_log`.

Verdict fields and `outcome_log` follow the shared lifecycle contract in [`brain/corrections.md`](../corrections.md). `verdict-and-corrections` updates those fields after human feedback.
