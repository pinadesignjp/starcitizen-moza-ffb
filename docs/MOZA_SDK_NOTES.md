# MOZA SDK notes (flight base force feedback)

Things learned the hard way while building this project, tested on an AB6 with MOZA SDK 1.0.0.6.
MOZA's own guide (`FlightBase_Force_Feedback_Command_Guide.md` in the SDK download) documents the commands
and field order but only shows a pitch example. Everything below was found by testing on hardware;
where something is an inference rather than a measurement, it says so.

## 1. MOZA Cockpit must be running

With MOZA Cockpit closed, the SDK still initializes, opens the base, and every FFB command returns
`NO_ERROR` - but **the base produces no force**. Reopen Cockpit and the same commands work.
There is no error to catch, so check for the Cockpit process at startup (`warn_if_no_cockpit()` in `gear_ffb.py`).

## 2. Force direction: how roll works

`MainCtrl_FfbConstant` (604) takes 8 values in the C API:

```
effectBlockIndex, magnitude, duration_ms, enableX, enableY, directionEnable, directionX, directionY
```

The guide says both direction fields are "Angle * 100" (hundredths of a degree). In practice, **each axis
uses its own field**:

```
pitch force = magnitude x cos(directionY / 100 deg)
roll force  = magnitude x sin(directionX / 100 deg)
```

| Wanted | enableX, enableY, directionEnable, directionX, directionY |
|---|---|
| pitch, + = stick forward | `0, 1, 1, 0, 0` |
| pitch back | `0, 1, 1, 0, 18000` (or negative magnitude) |
| roll, + = stick **left** | `1, 1, 1, 9000, 9000` (negative magnitude = right) |
| roll right | `1, 1, 1, 27000, 9000` |
| diagonal forward-left | `1, 1, 1, 9000, 0` (both shares at full) |

How it was confirmed (all felt by hand, five rounds, `moza_axis_probe.py`):
- `directionY` 0 → forward, 18000 → back, 4500 → weaker forward, 9000 or 27000 → nothing (cos = 0).
- With X enabled: `directionX` 9000 → left share, 27000 → right share, 18000 → no roll, 4500 → partial left.
- `directionX 9000, directionY 9000` → pure left; `27000, 9000` → pure right. Both repeatable.
- X-only (`1, 0, 1, 9000, 0`) also rolls left. `directionEnable` made no observed difference.
- On diagonals the roll share feels stronger than pitch (the AB6's roll motor is the stronger one).

Not yet tested whether Periodic (606), Ramp (605) and Condition (607) follow the same model - they have the
same `enableAxis`/`directionX`/`directionY` fields, so probably. `gear_ffb.py` has an experimental boost-rumble
roll share (`BOOST["roll_dir_x"]`) to find out.

## 3. Periodic (606): `enableAxis` is packed

Constant takes X / Y / DirectionEnable as three separate values, but Periodic takes them packed into one:
X = 1, Y = 2, DirectionEnable = 4. `6` (Y + direction) is the tested pitch vibration.

```
effectBlockIndex, magnitude, offset, phase, period_ms, duration_ms, enableAxis, directionX, directionY
```

## 4. Effects, slots and cleanup

- Register with `MainCtrl_FfbNewEffect` (603) `[type, index]`: Constant = 1, Sine = 4 (full list in the guide);
  index 1-80. A reply of 0 means failure.
- Start / stop / free with `MainCtrl_FfbEffectOperation` (609): `[index, 1|0|2]`.
- `MainCtrl_FfbControl` (610) `[1]` starts calculation. The guide recommends `[2]` (reset and free **all**
  effects) first; this project skips that so it doesn't disturb other software using the base. Works fine.
- Give every effect a short `duration` and keep re-sending it while it should run. If your program dies, the
  force ends by itself. This project uses ~200 ms for held forces and 8 s for vibrations.
- Free your slots on exit.

## 5. Things that don't work the way you'd hope

- `Main_Steer_TorqueOutX` / `TorqueOutY` (readable parameters) look like a torque meter but aren't usable as
  one: a back pulse read the same sign as a forward pulse, and the X baseline drifted with nothing commanded.
- There was no per-axis "game FFB" setting muting roll; the parameter dump (`moza_dump.py`) shows all axis
  gains at 100 on a default setup. Roll silence was entirely the direction encoding.
- MOZA's DLL writes its log (in Chinese) straight to the console. `moza_probe.silence_native_console()` hides
  it; `enable_english_log()` routes it through Python with a partial translation.

## 6. Useful tools in this repo

- `moza_probe.py` - is the SDK there, is the base found, which FFB commands exist (sends nothing).
- `moza_dump.py` - every command and parameter the base exposes, with current values (reads only).
- `moza_axis_probe.py` - plays one light pulse per direction candidate and asks which way it went.
- `ApiDebugTool.exe` in the SDK download - MOZA's own interactive command/parameter browser.
