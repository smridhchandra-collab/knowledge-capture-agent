# Incident Write-up: Under-Shrink Film on Line 4, Cold Start After Weekend

Date: 2026-06-09
Type: incident
Author: Frank Delgado, Senior Line Technician, Line 4

## Summary

Monday morning startup, first bundles off the shrink tunnel came out
baggy — incomplete shrink, visible looseness at the bundle ends. Caught it
on the first-bundle inspection before anything shipped, but it took a
second warm-up pass to run clean.

## Investigation

Tunnel was set to 365°F on Zone 2, which is what I've been running the last
couple weeks as the plant's warmed up for summer. Checked the plant
temperature log — facilities had the AC running over the weekend since the
building was empty, so ambient was noticeably cooler Monday morning than
it's been most days recently, closer to a spring-morning temperature than
a summer-afternoon one. Film and bundles going into the tunnel that morning
hadn't gotten any of the ambient pre-heat benefit I'm normally counting on
when I run the reduced setpoint.

## Fix

Bumped Zone 2 back to the standard 375°F for the rest of that run. Full
shrink coverage came back immediately, no further baggy bundles.

## Takeaway

This is exactly the failure mode I flagged in my Zone 2 seasonal-adjustment
note from a couple weeks back — 365°F only works when ambient plant temp
is actually running warm. A weekend AC run cooled the building enough that
the "summer" setpoint failed on a Monday in early June. Going forward, I'm
treating 365°F as something to confirm with a test bundle after any period
the plant's been unusually cool (weekend AC, cold snap, etc.), not
something to leave dialed in on autopilot through the whole season.
