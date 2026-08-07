# Incident Write-up: Label Misapplication on Checkweigher Reject Lane

Date: 2026-06-16
Type: incident
Author: Frank Delgado, Senior Line Technician, Line 4

## Summary

Noticed a run of cases coming off the reject lane with labels applied
crooked enough to be a legibility concern (best-by date partially
obscured), not just a cosmetic issue. Reject lane volume had been running
higher than normal for about an hour before I caught it.

## Investigation

The label applicator on the reject lane runs off the same case-present
sensor trigger as the main line applicator, but the reject lane conveyor
runs slightly faster than the main line by design (clears the lane faster
to avoid backup). That speed difference means the timing window between
"case triggers sensor" and "case reaches the label head" is shorter on the
reject lane than the applicator's default timing assumes — the applicator
isn't configured with a lane-specific timing offset, since normally reject
volume is low enough it's not noticeable.

This only shows up when reject volume runs elevated for a stretch, because
that's the only time cases are moving through that lane fast and steady
enough for the timing mismatch to matter. On a normal shift with occasional
rejects it never comes up.

## Fix

There's a manual timing trim on the label applicator's control panel
(a small offset dial, not something in any manual I've seen) that I nudge
about two clicks earlier whenever I notice reject volume running high for
a sustained period. Corrects the crooked application within a few cases.
Nudge it back when reject volume returns to normal, since the two-click
offset over-corrects at normal reject-lane speed.

## Note

This isn't tied to any documented procedure I'm aware of — no SOP covers
the label applicator specifically. Just something learned from watching it
happen enough times. Whoever's running this line should know the trim dial
exists and what it's for, since it's not written down anywhere else.
