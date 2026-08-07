# Incident Write-up: Pallet Instability During Transport — Lot 24601

Date: 2026-04-01
Type: incident
Author: Frank Delgado, Senior Line Technician, Line 4

## Summary

Warehouse flagged three pallets from Lot 24601 as leaning noticeably (est.
3-4 inches off vertical at the top layer) after forklift transport to
staging. No product loss, but one pallet was close enough to tipping that
the forklift operator flagged it rather than racking it.

## Investigation

Pulled the build records — standard 10-layer, 8-cases-per-layer pattern,
80 cases total, nothing unusual about the build itself. Went and physically
handled cases from this lot versus an older lot still in the warehouse. The
newer board (same recycled-content lot that's been giving us flap-tuck
trouble since January) is noticeably less rigid under hand pressure —
flexes more, less resistance to compression. My read is that reduced case
rigidity is letting the upper layers shift laterally under normal forklift
handling in a way the older, stiffer board didn't.

## Interim Fix

Started interleaving a slip sheet every 5 layers on this board lot — so
one slip sheet after layer 5, none elsewhere, same 80-case count and same
brick pattern otherwise. Rebuilt one of the leaning pallets this way as a
test and it held vertical through a repeat forklift handling test. Have
been running new pallets on this lot with the slip-sheet interleave since.

## Disposition

This is a workaround on top of the standard pattern, not a formal spec
change — nobody in Engineering has signed off on it yet. Flagging as open:
if the board spec issue doesn't get resolved (see Quality's ongoing
corrugate qualification review), this probably needs to become a real,
documented pattern change for this board lot rather than something only I
know to do.
