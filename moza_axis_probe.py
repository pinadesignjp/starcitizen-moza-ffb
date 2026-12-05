"""Bench test: find how the Constant command (604) does ROLL (sideways) force on the MOZA base.

Pitch works with:  enableX=0, enableY=1, directionEnable=1, directionX=0, directionY=0.
The same pulse with enableX=1/enableY=0 gave no sideways feel, so the direction fields probably
mean something else (e.g. an angle, like Windows FFB: 0 = forward/back, 9000 = sideways in
hundredths of a degree). This plays one short pulse per candidate; you say which way it went.

Safety: magnitude capped at 2500, duration at 200 ms, own effect slot (68), stops and frees it
on exit. Game closed, hand resting lightly on the stick.

Run:
    py moza_axis_probe.py                         # all candidates, 1500 / 120 ms
    py moza_axis_probe.py --only P H I J K        # round 2: the angle test
    py moza_axis_probe.py --only P X1 X2 X3 Y1 XY            # round 3: per-axis mode
    py moza_axis_probe.py --only P J X1 X2 X3 --reset        # round 3b: same after official reset
    py moza_axis_probe.py --only P H J X1 Y1 --measure --duration 400   # objective: read the base's torque
    py moza_axis_probe.py --only P P P P Y1 Y1 H H --measure --duration 400   # repeatability
    py moza_axis_probe.py --only P C R45 R180 R270 RXY RDO C --magnitude 2500 --duration 300   # round 4
    py moza_axis_probe.py --only P RL RR RD B2 RR RL --magnitude 2500 --duration 300           # round 5
    py moza_axis_probe.py --only C D              # just some
    py moza_axis_probe.py --magnitude 2000
"""
import argparse
import ctypes as C
import sys
import time

import moza_bump as mb
import moza_probe as mp

MAX_MAGNITUDE = 2500
MAX_DURATION_MS = 500   # longer pulses allowed so --measure can catch the torque readout


def measure_torque(sdk, handle, ids, seconds):
    """Poll Main_Steer_TorqueOutX/Y while a pulse plays; return (peakX, peakY, samples)."""
    peak = [0.0, 0.0]
    samples = 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for i, pid in enumerate(ids):
            v = mp.MozaValue()
            if sdk.Moza_DeviceParameterFetchSync(handle, pid, 100, C.byref(v)) == 0:
                x = mp.value_to_py(v)
                if isinstance(x, (int, float)) and abs(x) > abs(peak[i]):
                    peak[i] = float(x)
            sdk.Moza_ValueDestroy(C.byref(v))
        samples += 1
    return peak[0], peak[1], samples

# label: (enableX, enableY, directionEnable, directionX, directionY, what it tests)
CANDIDATES = {
    "A": (1, 0, 0, 0, 0, "X axis on, direction off"),
    "B": (1, 0, 1, 9000, 0, "X axis on, angle 9000 (90.00 deg) in directionX"),
    "C": (1, 1, 1, 9000, 0, "both axes on, angle 9000 in directionX"),
    "D": (0, 1, 1, 9000, 0, "Y axis on, rotated by 9000"),
    "E": (1, 1, 1, 0, 9000, "both axes on, 9000 in directionY"),
    "F": (1, 1, 1, 90, 0, "both axes on, angle 90 (whole degrees)"),
    "G": (1, 0, 1, 1, 0, "X axis on, direction vector (1, 0)"),
    "P": (0, 1, 1, 0, 0, "control: the known-good pitch pulse"),
    # Round 2: is directionY an angle in hundredths of a degree? (E = 9000 went silent)
    "H": (1, 1, 1, 0, 18000, "both on, directionY 18000 (expect BACK if it's an angle)"),
    "I": (1, 1, 1, 0, 4500, "both on, directionY 4500 (expect WEAKER forward)"),
    "J": (1, 1, 1, 0, 27000, "both on, directionY 27000 (sideways, other side)"),
    "K": (0, 1, 1, 0, 18000, "Y only, directionY 18000"),
    # Round 3: DirectionEnable OFF = per-axis mode (USB PID convention). Round 1's A was the
    # swallowed first pulse, so this mode is effectively untested.
    "X1": (1, 0, 0, 0, 0, "X only, DirectionEnable OFF (per-axis roll)"),
    "X2": (1, 0, 0, 9000, 0, "X only, DirectionEnable OFF, directionX 9000"),
    "X3": (1, 0, 0, 0, 9000, "X only, DirectionEnable OFF, directionY 9000"),
    "Y1": (0, 1, 0, 0, 0, "Y only, DirectionEnable OFF (pitch control for this mode)"),
    "XY": (1, 1, 0, 0, 0, "X and Y, DirectionEnable OFF (expect diagonal?)"),
    # Round 4: C (both on, directionX 9000) is the only command that ever went sideways (LEFT once).
    # Vary directionX alone with both axes on.
    "R45": (1, 1, 1, 4500, 0, "both on, directionX 4500"),
    "R180": (1, 1, 1, 18000, 0, "both on, directionX 18000"),
    "R270": (1, 1, 1, 27000, 0, "both on, directionX 27000 (expect RIGHT if C was left?)"),
    "RXY": (1, 1, 1, 9000, 9000, "both on, directionX 9000 + directionY 9000"),
    "RDO": (1, 1, 0, 9000, 0, "both on, DirectionEnable OFF, directionX 9000"),
    # Round 5: confirm the model  pitch = cos(directionY), roll = sin(directionX), + = left
    "RL": (1, 1, 1, 9000, 9000, "PURE LEFT predicted (= RXY)"),
    "RR": (1, 1, 1, 27000, 9000, "PURE RIGHT predicted"),
    "RD": (1, 1, 1, 4500, 4500, "fwd-LEFT diagonal, equal shares predicted"),
    "B2": (1, 0, 1, 9000, 0, "X only, Y off: LEFT if model holds, nothing if Y must be on"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default=mp.DEFAULT_DLL)
    ap.add_argument("--magnitude", type=int, default=1500)
    ap.add_argument("--duration", type=int, default=120, help="ms")
    ap.add_argument("--only", nargs="+", choices=sorted(CANDIDATES), help="test only these")
    ap.add_argument("--slot", type=int, default=68)
    ap.add_argument("--reset", action="store_true",
                    help="official startup: FfbControl(2) reset/free all effects, then (1). "
                         "Frees ALL effect slots on the base (any running gear_ffb.py loses its effects)")
    ap.add_argument("--measure", action="store_true",
                    help="read the base's own torque output (Main_Steer_TorqueOutX/Y) during each pulse")
    ap.add_argument("--warmup", action="store_true", help="send a zero-strength pulse first (off by default)")
    ap.add_argument("--sdk-log", action="store_true", help="show MOZA's internal log, translated to English")
    ap.add_argument("--no-quiet", action="store_true", help="let MOZA's DLL print its raw (Chinese) log")
    args = ap.parse_args()

    if not 0 < abs(args.magnitude) <= MAX_MAGNITUDE:
        sys.exit(f"Magnitude must be 1-{MAX_MAGNITUDE}.")
    if not 1 <= args.duration <= MAX_DURATION_MS:
        sys.exit(f"Duration must be 1-{MAX_DURATION_MS} ms.")
    order = args.only or list(CANDIDATES)

    try:
        import gear_ffb
        gear_ffb.warn_if_no_cockpit()
    except Exception:
        pass
    if not args.no_quiet:
        mp.silence_native_console()   # must come before load_sdk
    sdk = mp.load_sdk_or_exit(args.dll)
    mb.add_signatures(sdk)
    if args.sdk_log:
        mp.enable_english_log(sdk)
    sdk.Moza_DeviceParameterFetchSync.restype = C.c_int
    sdk.Moza_DeviceParameterFetchSync.argtypes = [C.c_void_p, C.c_int32, C.c_int32, C.POINTER(mp.MozaValue)]
    if sdk.Moza_Initialize() != 0:
        sys.exit("Moza_Initialize failed. Run moza_probe.py for details.")
    handle = C.c_void_p()
    slot = 0
    results = []
    torque_ids = []
    try:
        base = None
        for _ in range(30):
            n = C.c_uint32(0)
            sdk.Moza_DeviceGetList(None, C.byref(n))
            if n.value:
                buf = (mp.DeviceInfo * n.value)()
                if sdk.Moza_DeviceGetList(buf, C.byref(n)) == 0:
                    base = next((d for d in buf[: n.value] if d.category == mp.DC_AS
                                 and d.type & mp.DT_AS_FLIGHTBASE and d.state == mp.DS_NORMAL), None)
                    if base:
                        break
            time.sleep(0.1)
        if base is None or sdk.Moza_DeviceOpen(base.id, C.byref(handle)) != 0:
            sys.exit("Flight base not found or could not be opened.")

        print(f"\nOpened {base.name.decode(errors='replace')!r}")
        if args.measure:
            for name in (b"Main_Steer_TorqueOutX", b"Main_Steer_TorqueOutY"):
                pid = C.c_int32(-1)
                if sdk.Moza_DeviceParameterGetIdByName(handle, name, C.byref(pid)) != 0:
                    sys.exit(f"Parameter {name.decode()} not found; can't --measure.")
                torque_ids.append(pid.value)
            rx, ry, _ = measure_torque(sdk, handle, torque_ids, 0.3)
            print(f"Torque at rest: X {rx:+.4f}  Y {ry:+.4f}")
        print(f"Pulse: magnitude {args.magnitude}, {args.duration} ms. Candidates: {' '.join(order)}")
        input("Game closed? Hand resting LIGHTLY on the stick? Press Enter to start (Ctrl+C aborts)... ")

        if args.reset:
            mb.send(sdk, handle, mb.CMD_CONTROL, [2], "Control(reset + free all effects)")
        mb.send(sdk, handle, mb.CMD_CONTROL, [mb.CONTROL_START_CALC], "Control(start calculation)")
        rc, reply = mb.send(sdk, handle, mb.CMD_NEW_EFFECT, [mb.EFFECT_TYPE_CONSTANT, args.slot],
                            "NewEffect(constant)")
        slot = mb.first_int(reply) if rc == 0 else 0
        if not slot:
            sys.exit("Effect registration failed. Nothing was started.")
        if args.warmup:
            # Zero-strength warm-up. Correlated with MORE lost pulses on 2026-12-04, so off by default.
            mb.send(sdk, handle, mb.CMD_CONSTANT, [slot, 0, 10, 0, 1, 1, 0, 0], "Constant(warm-up, zero)")
            mb.send(sdk, handle, mb.CMD_EFFECT_OP, [slot, mb.OP_START], "EffectOperation(warm-up)")
            time.sleep(0.2)

        for label in order:
            ex, ey, de, dx, dy, what = CANDIDATES[label]
            while True:
                input(f"\n[{label}] {what}. Enter to play... ")
                rc, _ = mb.send(sdk, handle, mb.CMD_CONSTANT,
                                [slot, args.magnitude, args.duration, ex, ey, de, dx, dy], "Constant(parameters)")
                mb.send(sdk, handle, mb.CMD_EFFECT_OP, [slot, mb.OP_START], "EffectOperation(start)")
                torque = ""
                if torque_ids:
                    px, py, n = measure_torque(sdk, handle, torque_ids, args.duration / 1000 + 0.1)
                    torque = f"torque peak X {px:+.4f}  Y {py:+.4f}  ({n} reads)"
                    print(f"  {torque}")
                    time.sleep(0.2)
                else:
                    time.sleep(args.duration / 1000 + 0.3)
                mb.send(sdk, handle, mb.CMD_EFFECT_OP, [slot, mb.OP_STOP], "EffectOperation(stop)")
                felt = input("  Which way? f b l r, diagonals fl fr bl br, n = nothing, a = play again: ").strip().lower()[:2]
                if felt != "a":
                    break
            word = {"f": "forward", "b": "back", "l": "LEFT", "r": "RIGHT",
                    "fl": "fwd-LEFT", "fr": "fwd-RIGHT", "bl": "back-LEFT", "br": "back-RIGHT",
                    "lf": "fwd-LEFT", "rf": "fwd-RIGHT", "lb": "back-LEFT", "rb": "back-RIGHT"}.get(felt, "nothing")
            results.append((label, what, mp.err(rc), word, torque))
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        if handle.value and slot:
            print("\nCleanup:")
            try:
                mb.send(sdk, handle, mb.CMD_EFFECT_OP, [slot, mb.OP_STOP], "EffectOperation(stop)")
                mb.send(sdk, handle, mb.CMD_EFFECT_OP, [slot, mb.OP_FREE], "EffectOperation(free)")
            except Exception as e:
                print(f"  cleanup error: {e}")
        if handle.value:
            sdk.Moza_DeviceClose(handle)
        sdk.Moza_Shutdown()

    if results:
        print("\nSummary (paste this back):")
        for label, what, rc, word, torque in results:
            print(f"  [{label}] {what:50} command={rc:18} -> {word:8} {torque}")


if __name__ == "__main__":
    main()
