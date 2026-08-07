# Incident Write-up: Case Splitting at Flap-Tuck Station

Date: 2026-01-26
Type: incident
Author: Frank Delgado, Senior Line Technician, Line 4

## Summary

Follow-up on the flap-splitting issue from December. Ran a controlled
comparison this week now that we've had a few weeks on the lower torque
setting: pulled 200 cases each at the old setting and the 38 setting,
counted splits.

## Findings

- Old torque setting: 6 splits / 200 cases (3.0%)
- 38 setting: 0 splits / 200 cases

Also checked flap closure quality on the 38 batch under the light-table
inspection we use for that — no under-closure flags, all within spec on
that check.

## Root Cause (working theory)

Pulled a few uncut blanks from the new lot and flexed them by hand next to
old-lot blanks. New lot cracks at a noticeably lower flex force right along
the score line. Consistent with what Quality mentioned about the recycled
content bump in the new corrugate spec — more recycled fiber tends to run
more brittle at score lines, especially in humid conditions. This isn't a
one-off bad pallet of board, it's the whole new lot behaving this way.

## Disposition

Continuing to run the flap-tuck station at the reduced setting on this
board lot. No customer complaints or downstream failures tied to this so
far. Recommend Quality's board-spec review either get the new lot's score
scoring adjusted at the supplier, or we formally requalify the tuck
parameters for recycled-content board — right now this is just me running
it lower and nobody upstream has signed off on that as a permanent change.
