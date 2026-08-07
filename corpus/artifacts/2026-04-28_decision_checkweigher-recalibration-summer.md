# Decision Log: Checkweigher Recalibration Frequency, Summer Months

Date: 2026-04-28
Type: decision
Author: Frank Delgado, Senior Line Technician, Line 4

## Context

Standard checkweigher zero/tare calibration is every 4 hours per the SOP.
Every summer for the last several years I've seen the checkweigher start
drifting out of tolerance faster than that on Line 4 specifically —
readings creeping high by hour 3 instead of holding to hour 4. Line 4's
checkweigher sits right next to the shrink tunnel exhaust vent, and I'm
fairly confident the heat and humidity coming off that vent during summer
is affecting the load cell — other lines' checkweighers, further from any
heat source, don't show the same drift pattern on the same schedule.

## Decision

Starting this week (as ambient temps climb), recalibrating the Line 4
checkweigher every 2 hours instead of every 4, May through roughly
September. Back to the standard 4-hour interval the rest of the year.

## Rationale

Two consecutive out-of-tolerance readings trigger an auto-divert to reject
per the fault-handling procedure, and during summer we were seeing that
happen close to hour 3 on a non-trivial number of shifts, meaning product
was drifting toward the reject threshold before the scheduled recal even
caught it. Tighter interval keeps us ahead of the drift instead of chasing
it.

## Next Steps

This is really an environmental/placement issue, not a calibration
frequency issue at its root — flagging to Facilities separately about
shielding or relocating away from the vent. If that gets fixed, the
2-hour summer interval probably isn't needed anymore. Until then, I'm
running 2-hour recal by hand during the warm months.
