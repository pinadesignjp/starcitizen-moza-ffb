"""First force test: one short constant-force pulse on the MOZA flight base.

Also a LIBRARY: gear_ffb.py and the probe tools import its send() helper and command constants,
so keep this file even if you never run it.

Safety design:
  - asks for Enter before anything moves, with a countdown
  - magnitude and duration are clamped (raise the caps only on purpose)
  - uses ONE effect slot of its own; does NOT send the global reset/stop-all,
    so MOZA Cockpit's own effects (e.g. centering) are left alone
  - always stops and frees its slot on the way out, even after errors or Ctrl+C

Run (game closed, hand resting lightly on the stick):
    py moza_bump.py                      # 300 magnitude, 150 ms, pitch axis
    py moza_bump.py --magnitude 600      # the SDK guide's own example value
    py moza_bump.py --magnitude -300     # opposite direction
    py moza_bump.py --count 3            # three pulses, 1 s apart
    py moza_bump.py --axis x             # roll axis instead of pitch (+ = left)
"""
import argparse
import ctypes as C
import sys
import time

import moza_probe as mp

DEFAULT_CAP = 2000        # default safety cap; raise per run with --max
ABSOLUTE_CAP = 6000       # --max can't go above this (if +/-10000 = full scale, 60%)
MAX_DURATION_MS = 500

CMD_NEW_EFFECT = 603
CMD_CONSTANT = 604
CMD_EFFECT_OP = 609
CMD_CONTROL = 610
EFFECT_TYPE_CONSTANT = 1
OP_STOP, OP_START, OP_FREE = 0, 1, 2
CONTROL_START_CALC = 1


def add_signatures(sdk):
    H = C.c_void_p
    sdk.Moza_ValueCreate.restype = C.c_uint8
    sdk.Moza_ValueCreate.argtypes = [C.c_int, C.POINTER(mp.MozaValue), C.c_uint32]
    sdk.Moza_DeviceCommandSendSync.restype = C.c_int
    sdk.Moza_DeviceCommandSendSync.argtypes = [H, C.c_int32, C.POINTER(mp.MozaValue), C.c_int32,
                                               C.POINTER(mp.MozaValue)]


def send(sdk, handle, command_id, args, label, verbose=True):
    """Send a command with a flat list of integers, synchronously. Returns (rc, reply)."""
    req = mp.MozaValue()
    reply = mp.MozaValue()
    if not sdk.Moza_ValueCreate(mp.VT_LIST, C.byref(req), len(args)):
        raise RuntimeError("Moza_ValueCreate failed")
    try:
        for i, a in enumerate(args):
            req.data.listValue.items[i].type = mp.VT_INT
            req.data.listValue.items[i].data.intValue = int(a)
        rc = sdk.Moza_DeviceCommandSendSync(handle, command_id, C.byref(req), 1000, C.byref(reply))
        result = mp.value_to_py(reply) if rc == 0 else None
        if verbose or rc != 0:
            print(f"  {label:34} args={args}  -> {mp.err(rc)}"
                  + (f"  reply={result}" if result is not None and result != "<type 0>" else ""))
        return rc, result
    finally:
        sdk.Moza_ValueDestroy(C.byref(reply))
        sdk.Moza_ValueDestroy(C.byref(req))


def first_int(x):
    while isinstance(x, list) and x:
        x = x[0]
    return x if isinstance(x, int) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default=mp.DEFAULT_DLL)
    ap.add_argument("--magnitude", type=int, default=300)
    ap.add_argument("--duration", type=int, default=150, help="ms")
    ap.add_argument("--axis", choices=["x", "y"], default="y", help="y = pitch (fore/aft), x = roll")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--gap", type=float, default=1.0, help="seconds between pulses")
    ap.add_argument("--slot", type=int, default=64, help="effect block index 1-80")
    ap.add_argument("--max", type=int, default=DEFAULT_CAP,
                    help=f"safety cap for this run (default {DEFAULT_CAP}, at most {ABSOLUTE_CAP})")
    args = ap.parse_args()

    if not 0 < args.max <= ABSOLUTE_CAP:
        sys.exit(f"--max must be 1-{ABSOLUTE_CAP}.")
    if abs(args.magnitude) > args.max:
        sys.exit(f"Magnitude {args.magnitude} is above this run's cap of {args.max}. "
                 f"Add --max {abs(args.magnitude)} if you mean it.")
    if not 1 <= args.duration <= MAX_DURATION_MS:
        sys.exit(f"Duration must be 1-{MAX_DURATION_MS} ms.")
    if not 1 <= args.slot <= 80:
        sys.exit("Slot must be 1-80.")

    sdk = mp.load_sdk_or_exit(args.dll)
    add_signatures(sdk)
    if sdk.Moza_Initialize() != 0:
        sys.exit("Moza_Initialize failed. Run moza_probe.py for details.")

    handle = C.c_void_p()
    slot = 0
    try:
        base = None
        for _ in range(20):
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
        if base is None:
            sys.exit("Flight base not found.")
        if sdk.Moza_DeviceOpen(base.id, C.byref(handle)) != 0:
            sys.exit("Could not open the flight base.")
        print(f"\nOpened {base.name.decode(errors='replace')!r}")

        # Direction model (docs/MOZA_SDK_NOTES.md): pitch share = cos(directionY), roll share = sin(directionX)
        direction = [1, 1, 1, 9000, 9000] if args.axis == "x" else [0, 1, 1, 0, 0]
        print(f"\nPlan: {args.count} pulse(s), magnitude {args.magnitude}, {args.duration} ms, "
              f"{'roll (X)' if args.axis == 'x' else 'pitch (Y)'} axis, slot {args.slot}.")
        input("Game closed? Hand resting LIGHTLY on the stick? Press Enter to continue (Ctrl+C aborts)... ")
        for i in (3, 2, 1):
            print(f"  {i}...")
            time.sleep(0.7)

        print("\nSetup:")
        send(sdk, handle, CMD_CONTROL, [CONTROL_START_CALC], "Control(start calculation)")
        rc, reply = send(sdk, handle, CMD_NEW_EFFECT, [EFFECT_TYPE_CONSTANT, args.slot],
                         "NewEffect(constant)")
        slot = first_int(reply) if rc == 0 else 0
        if not slot:
            sys.exit("Effect registration failed (reply 0 means failure). Nothing was started.")
        if slot != args.slot:
            print(f"  note: device assigned slot {slot}")

        for n in range(args.count):
            print(f"\nPulse {n + 1}/{args.count}:")
            # Flattened order, confirmed by the probe (8 request args):
            # effectBlockIndex, magnitude, duration, enableX, enableY, directionEnable, directionX, directionY
            send(sdk, handle, CMD_CONSTANT,
                 [slot, args.magnitude, args.duration] + direction, "Constant(parameters)")
            send(sdk, handle, CMD_EFFECT_OP, [slot, OP_START], "EffectOperation(start)")
            time.sleep(args.duration / 1000 + 0.2)
            send(sdk, handle, CMD_EFFECT_OP, [slot, OP_STOP], "EffectOperation(stop)")
            if n + 1 < args.count:
                time.sleep(args.gap)
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        if handle.value and slot:
            print("\nCleanup:")
            try:
                send(sdk, handle, CMD_EFFECT_OP, [slot, OP_STOP], "EffectOperation(stop)")
                send(sdk, handle, CMD_EFFECT_OP, [slot, OP_FREE], "EffectOperation(free)")
            except Exception as e:  # never let cleanup errors hide the original one
                print(f"  cleanup error: {e}")
        if handle.value:
            sdk.Moza_DeviceClose(handle)
        sdk.Moza_Shutdown()
    print("\nDone.")


if __name__ == "__main__":
    main()
