# Tuning the feel

All settings live in tables at the top of `gear_ffb.py`. The bench (`ffb_bench.py`) uses the same tables,
so the loop is: edit → restart the bench → press the key again. Many things can also be tried with bench
options, without editing anything.

## Overall strength

- `--scale 0.5` on the bench or in game: everything at half strength (0.1 - 1.5).
- MOZA Cockpit's overall strength applies on top.
- Hard ceilings, never exceeded whatever the tables say: `PULSE_CAP` 6000 (thumps), `VIBE_CAP` 3000 (rumbles),
  `HOLD_CAP` / `SURGE_CAP` 2500 (held forces). Magnitudes are MOZA SDK units; ±10000 is presumably full scale.

## Bench options

| Option | What it changes | Default |
|---|---|---|
| `--scale` | everything | 1.0 |
| `--gear-s`, `--vtol-s` | gear / VTOL travel time the bench simulates | 4.3 / 1.6 s (Constellation) |
| `--flip-touchdown` | touchdown hits pull back instead of pushing forward | off |
| `--double-ms`, `--double-sink` | double-bump gap and landing sink rate (keys 5/6) | 90 ms / 1.5 m/s |
| `--boost-max` | boost rumble at full output | 1400 |
| `--boost-accel` | acceleration the boost keys simulate | 50 m/s² |
| `--surge-per` | acceleration push per m/s² | 25 |
| `--no-surge` | boost without the acceleration push | off |
| `--boost-roll` | experimental sideways share in the boost rumble (`directionX`, e.g. 3000) | 0 |

## The tables

| Table | Controls |
|---|---|
| `DOORS`, `STRUT`, `RAMP`, `LOCK`, `REVERSE` | gear and VTOL transitions |
| `VTOL_SWING` | the VTOL push during travel (peak, direction) |
| `TOUCHDOWN` | impact curve, rebound, bottom-out, shudder, double bump, direction |
| `BUFFET`, `HOVER` | VTOL airflow buffet and ground-effect thrum |
| `BOOST` | boost rumble strength, frequency, low-reserve roughness |
| `SURGE` | boost acceleration push: strength per m/s², cap, smoothing, glitch filter |

Positive magnitude = stick forward (pitch) or left (roll).

## Reference numbers from real flights

From a 28-minute Constellation flight on LIVE 4.10 (recorded at 5 frames/s):

**Boost acceleration**

| Situation | Measured |
|---|---|
| boost in thick air (city climb-out, moon atmosphere) | about +10 to +20 m/s² |
| boost in space / thin air | +55 to +68 m/s² (G meter 5.6 - 7.4) |
| braking with boost | -25 to -54 m/s² |

With `SURGE["per_ms2"] = 25` the push reaches its 1500 cap at 60 m/s², so space boosts max it out and
atmospheric boosts are a light pull (250 - 500). Raise `per_ms2` to ~30 - 35 for a firmer atmospheric feel.

**Touchdowns** (peak sink in the 0.6 s before contact)

| Landing | Sink | Current tier |
|---|---|---|
| station pad | 3.9 m/s | firm (impact ~4800 + light shudder) |
| moon, VTOL | 2.3 m/s | normal, just over the shudder threshold (2.0) |
| moon, VTOL | 1.7 m/s | normal |
| city pad, VTOL | 0.9 m/s | soft-normal |

If your ordinary landings shudder, raise `TOUCHDOWN["shudder_above_sink"]` (e.g. to 3.0).

**Speed jumps.** The speed value jumps (e.g. 838 → 0, or by hundreds of m/s at the atmosphere edge) when the
game switches reference frame. `SURGE["jump_limit"]` (300 m/s²) filters these; real boost accelerations never
came close in the recording. One fast atmosphere entry read about -280 m/s² with the G meter at 25 G - that one
passes through as a short, capped forward shove.
