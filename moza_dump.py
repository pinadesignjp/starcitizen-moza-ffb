"""Read-only MOZA dump: every command and every parameter the flight base exposes.

Sends NO force-feedback commands and changes NO settings. It only:
  1. lists all device commands (id, name, request/response argument counts)
  2. lists all device parameters (id, name, readable/writable)
  3. reads the current value of each readable parameter
and writes it all to moza_dump.txt (also printed, with FFB/axis-looking names marked '*').

Purpose: look for anything roll/axis/FFB-related we haven't used yet - e.g. a per-axis gain or
enable that would explain why roll force is accepted (NO_ERROR) but never felt.

Run:
    py moza_dump.py
    py moza_dump.py --no-values      # skip reading values (faster)
"""
import argparse
import ctypes as C
import sys
import time

import moza_probe as mp

KEYWORDS = ("ffb", "force", "roll", "pitch", "aileron", "elevator", "axis", "gain", "x", "y", "spring", "damp",
            "friction", "inertia", "effect", "game", "direction", "strength", "torque")


class ParameterInfo(C.Structure):
    _pack_ = 1
    _fields_ = [("id", C.c_int32), ("name", C.c_char * 64), ("readable", C.c_uint8),
                ("writable", C.c_uint8), ("reserved", C.c_void_p)]


assert C.sizeof(ParameterInfo) == 78, C.sizeof(ParameterInfo)


def interesting(name):
    n = name.lower()
    # 'x'/'y' only as whole tokens, so we don't flag every name containing an x
    tokens = n.replace("_", " ").replace("-", " ").split()
    return any(k in n for k in KEYWORDS if len(k) > 1) or "x" in tokens or "y" in tokens


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default=mp.DEFAULT_DLL)
    ap.add_argument("--no-values", action="store_true")
    ap.add_argument("--out", default="moza_dump.txt")
    ap.add_argument("--sdk-log", action="store_true", help="show MOZA's internal log, translated to English")
    ap.add_argument("--no-quiet", action="store_true", help="let MOZA's DLL print its raw (Chinese) log")
    args = ap.parse_args()

    if not args.no_quiet:
        mp.silence_native_console()   # must come before load_sdk
    sdk = mp.load_sdk_or_exit(args.dll)
    if args.sdk_log:
        mp.enable_english_log(sdk)
    H = C.c_void_p
    sdk.Moza_DeviceCommandGetList.restype = C.c_int
    sdk.Moza_DeviceCommandGetList.argtypes = [H, C.POINTER(mp.CommandInfo), C.POINTER(C.c_uint32)]
    sdk.Moza_DeviceParameterGetList.restype = C.c_int
    sdk.Moza_DeviceParameterGetList.argtypes = [H, C.POINTER(ParameterInfo), C.POINTER(C.c_uint32)]

    if sdk.Moza_Initialize() != 0:
        sys.exit("Moza_Initialize failed. Is MOZA Cockpit running? Try moza_probe.py.")
    handle = C.c_void_p()
    lines = []

    def out(s=""):
        print(s)
        lines.append(s)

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
        out(f"Device: {base.name.decode(errors='replace')!r}  SDK {sdk.Moza_GetSdkVersionString().decode()}")

        # ---- commands ----
        n = C.c_uint32(0)
        sdk.Moza_DeviceCommandGetList(handle, None, C.byref(n))
        cmds = (mp.CommandInfo * n.value)()
        rc = sdk.Moza_DeviceCommandGetList(handle, cmds, C.byref(n))
        out(f"\n=== Commands ({n.value}, {mp.err(rc)}) ===   * = FFB/axis-looking name")
        for c in sorted(cmds[: n.value], key=lambda c: c.id):
            name = c.name.decode(errors="replace")
            out(f"{'*' if interesting(name) else ' '} {c.id:6}  {name:40} req={c.requestArgumentsCount:<3} "
                f"resp={c.responseArgumentsCount}")

        # ---- parameters ----
        n = C.c_uint32(0)
        sdk.Moza_DeviceParameterGetList(handle, None, C.byref(n))
        params = (ParameterInfo * n.value)()
        rc = sdk.Moza_DeviceParameterGetList(handle, params, C.byref(n))
        out(f"\n=== Parameters ({n.value}, {mp.err(rc)}) ===   * = FFB/axis-looking name")
        for p in sorted(params[: n.value], key=lambda p: p.id):
            name = p.name.decode(errors="replace")
            rw = ("R" if p.readable else "-") + ("W" if p.writable else "-")
            value = ""
            if p.readable and not args.no_values:
                v = mp.MozaValue()
                rc = sdk.Moza_DeviceParameterGetValueSync(handle, p.id, 800, C.byref(v))
                value = f"= {mp.value_to_py(v)!r}" if rc == 0 else f"(read: {mp.err(rc)})"
                sdk.Moza_ValueDestroy(C.byref(v))
            out(f"{'*' if interesting(name) else ' '} {p.id:6}  {name:40} {rw}  {value}")
    finally:
        if handle.value:
            sdk.Moza_DeviceClose(handle)
        sdk.Moza_Shutdown()
        if lines:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            print(f"\nSaved to {args.out}. Nothing was sent to the device except reads.")


if __name__ == "__main__":
    main()
