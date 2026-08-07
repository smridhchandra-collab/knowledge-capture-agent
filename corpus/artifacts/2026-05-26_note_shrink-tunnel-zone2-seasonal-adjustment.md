# Project Note: Shrink Tunnel Zone 2 Temperature — Seasonal Adjustment

Date: 2026-05-26
Type: note
Author: Frank Delgado, Senior Line Technician, Line 4

## Background

SOP-SW-300 has Zone 2 fixed at 375°F year-round. For as long as I've run
this tunnel, I've backed Zone 2 down to around 365°F during the summer
stretch (roughly June through early September) and it still shrinks
clean — no baggy film, no wrinkling, same visual coverage as at 375°F the
rest of the year.

## Why this works (my understanding)

The tunnel setpoint isn't the only thing driving how much heat the film
actually sees — ambient plant temperature matters too, since the film and
bundles are pre-heated somewhat just sitting in a hotter plant before they
ever reach the tunnel infeed. In summer, with the plant running warmer
overall, the film's going into Zone 1 already carrier a bit more heat than
it would on a cold winter morning, so Zone 2 doesn't have to work as hard
to hit full shrink. 365°F in a hot plant seems to land in about the same
place, effectively, as 375°F in a cooler plant.

This is NOT a fixed "365 is the real number" thing — it's conditional on
ambient running warm. I want to flag that clearly because I could see
someone reading this note in isolation and just hard-coding 365°F, which
would be wrong on a cool day. See my incident write-up from a similar
situation (under-shrink after a cold start) for what happens when that
assumption doesn't hold.

## Recommendation

Not proposing to change the SOP's stated setpoint outright — 375°F should
stay as the default/cold-plant number. But an ambient-conditional note
(something like: "reduce Zone 2 toward 365°F when sustained plant ambient
is elevated, e.g. summer months, and confirm with a shrink-coverage test
bundle before relying on it") would capture what I actually do better than
either a flat 375°F or a flat 365°F.
