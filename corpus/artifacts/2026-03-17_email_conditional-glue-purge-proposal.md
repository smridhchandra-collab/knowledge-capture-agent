# Email: Proposal — Conditional Glue Purge Exception

Date: 2026-03-17
Type: email
From: Frank Delgado
To: Packaging Engineering Manager
Subject: Written proposal — glue purge exception (per changeover review 3/3)

## Body

As discussed at the changeover review, here's the proposal in writing.

Current procedure (SOP-CP-100, step 7) has us purge the glue lines for 90
seconds before the first case of any changeover. I'm proposing an
exception for one specific case:

**Proposed exception:** skip the 90-second purge when (a) the changeover is
between two case sizes using the same board stock/spec, and (b) the line
has been idle less than 45 minutes prior to changeover.

**Why:** glue viscosity in the lines stays within acceptable range under
those two conditions specifically — same board stock means no material
change driving different glue behavior, and under 45 minutes idle means the
glue hasn't started to skin over or drift out of temperature range in the
lines. I've run this exception informally on the 12-count-to-24-count
changeover for a long stretch with no bead-quality failures on the
first-case inspection.

**Why not broader:** any board stock change, or idle time over 45 minutes,
and I do the full purge — no exceptions there. Glue behavior isn't
consistent enough across those conditions to skip it safely.

**Estimated benefit:** roughly 2 minutes saved per qualifying changeover,
plus reduced glue waste.

Happy to run a formal validation batch if that's needed before this goes
into the SOP. Let me know.

Frank
