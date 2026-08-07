# Meeting Notes: Line 4 Changeover Efficiency Review

Date: 2026-03-03
Type: note
Attendees: Frank Delgado (Line 4), Line 4 shift leads, Packaging Engineering
(rep)

## Topic: Changeover time reduction

Engineering asked the group for ideas to shave time off changeovers ahead
of the Q2 volume ramp. I raised the glue purge step.

## My input

For the specific case where we're going 12-count to 24-count on the same
board stock — same corrugate spec, same glue, just a size change — I don't
do the full 90-second purge. The glue in the lines is already primed from
the run we just came off, and purging it anyway just wastes glue and adds
close to two minutes to a changeover that otherwise takes under five. I've
been doing this for a long time on this specific changeover pairing with
no bead-quality issues on the test case or downstream.

That said — this is NOT how I run every changeover. Any time we're
switching board stock (different spec, different supplier lot) or the line
has sat idle more than about 45 minutes, I do the full purge, no
exceptions. Glue viscosity drifts enough over an idle period, or differs
enough between board stocks, that skipping it there is asking for a bad
bead.

## Group discussion

Engineering rep asked me to write this up formally so it can be considered
for a documented exception rather than staying an unofficial thing I just
do. Agreed I'd send something in writing.

## Action Items

- Frank: send written proposal for a conditional glue-purge exception
  (same board stock, idle <45 min) — target: this week.
- Engineering: review and decide whether to formalize as a documented SOP
  exception.
