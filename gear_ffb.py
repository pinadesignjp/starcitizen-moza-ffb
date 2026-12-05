"""Gear and VTOL feel on the MOZA AB6, driven by Star Citizen telemetry.

  gear starts moving      -> "duh-dum" double pulse, then a vibration that builds up
                             over the travel ("brrrrrRRRR")
  gear reverses mid-way   -> single bump, vibration keeps going
  gear locks              -> vibration stops, then a thump
  VTOL starts moving      -> no clunk: a smooth push that swells and eases off over the travel
                             (nacelles swinging under load) plus a low ~12 Hz groan
  VTOL reaches position   -> soft settle, not a thump
  Travel time is learned per ship (class_name), so the build-up peaks at the lock.
  touchdown               -> impact scaled by sink rate, then a rebound; hard landings add a shudder
  VTOL mode, hovering low -> engine/duct stress thrum, stronger the closer to the ground (ground effect)
  VTOL mode, fast in air  -> airflow buffet that grows with dynamic pressure (density x speed^2)
  boost burning           -> engine rumble that follows boost output; rough when reserves are low,
                             cuts dead when the tank is empty
                          -> plus acceleration load: stick pulled back while speeding up,
                             pushed forward while braking (from the change in speed)
  seat exit / stream drop -> vibration stops

Six effect slots on the base, set up once at start:
  64 = constant force (bumps and thumps)
  65 = sine vibration (gear/VTOL travel rumble, landing shudder)
  66 = sine vibration (VTOL stress: ground-effect thrum + airflow buffet)
  67 = constant force, held (VTOL swing; refreshed every ~120 ms, dies on its own within 200 ms)
  69 = sine vibration (boost rumble)     (68 is left free for moza_axis_probe.py)
  70 = constant force, held (boost acceleration: pull back speeding up, push forward braking)

Test every effect without the game: py ffb_bench.py

Run (game running, MOZA Cockpit running):
    py gear_ffb.py
    py gear_ffb.py --dry-run        # no MOZA at all, just prints what it would do
    py gear_ffb.py --scale 0.8      # everything 20% weaker (ceilings always apply)
    py gear_ffb.py --sdk-log        # also show MOZA's internal log, translated to English
    py gear_ffb.py --no-quiet       # MOZA's raw (Chinese) log on the console, as before
Stop with Ctrl+C (all slots are stopped and freed on the way out).
"""
import argparse
import ctypes as C
import math
import os
import random
import subprocess
import sys
import time

import gear_events as ge
import moza_bump as mb
import moza_probe as mp
import telemetry_proto as tp

# ---- The feel. Edit these. ----
# Tuned in game on the Hornet F7A and 315p (MOZA Cockpit: Game FFB Gain 100%, Overall Intensity 60%).
# Each gear cycle has three phases, the way it feels:
#   DOORS  "duh-dum"         the gear doors opening: quick pulses when travel starts from rest
#   STRUT  "brrrrrRRRR"      the struts extending/retracting: a vibration that builds over the travel
#   LOCK   "THUMP"           locking into place
# Pulses: positive magnitude = stick pushed forward. 0 = off.

# Gear is mechanical (unlatch, buzz, CLUNK). VTOL is aerodynamic/hydraulic (swing, groan, settle),
# so it uses a different SHAPE, not just smaller numbers.

# DOORS: list of (magnitude, duration ms, pause after ms)
DOORS = {
    "gear": [(2400, 30, 80), (3360, 35, 0)],
    "vtol": [],                           # nothing unlatches: VTOL starts smoothly
}
# STRUT: (magnitude, period ms). 40 ms = 25 Hz. Ramps from RAMP[c][0] to RAMP[c][1] x magnitude over the travel.
STRUT = {
    "gear": (840, 40),                    # 25 Hz buzz
    "vtol": (450, 85),                    # ~12 Hz groan: lower, slower, softer
}
RAMP = {
    "gear": (0.5, 1.3),                   # builds hard into the lock
    "vtol": (0.8, 1.1),                   # nearly flat
}
# VTOL_SWING: a held push that swells and eases off over the travel (sine-shaped: 0 -> max -> 0).
# Direction: positive = stick pushed forward. Deploying pulls back, retracting pushes forward.
VTOL_SWING = {
    "max": 1400,                          # peak force; 0 = off
    "deploy": -1, "retract": +1,          # direction per travel
    "refresh_s": 0.08,                    # re-send at most this often (in practice every 2nd frame, ~120 ms)
}
HOLD_CAP = 2500                           # nothing above this is ever sent as a held force
HOLD_MS = 200                             # each send lasts this long, so the force dies by itself if we stop
# LOCK: (magnitude, duration ms)
LOCK = {
    ("gear", "DEPLOYED"): (6000, 50),     # gear locked down: the big one (at the 6000 ceiling)
    ("gear", "RETRACTED"): (4800, 50),    # gear locked up
    ("vtol", "DEPLOYED"): (1200, 70),     # soft settle
    ("vtol", "RETRACTED"): (1200, 70),
}
# Reversal mid-travel: (magnitude, duration ms)
REVERSE = {
    "gear": (2400, 40),
    "vtol": (1000, 60),
}
TRAVEL_GUESS_S = {"gear": 4.0, "vtol": 1.6}   # used until a ship's real travel time is learned

# TOUCHDOWN: strength follows the sink rate (steepest descent in the last ~0.6 s before contact).
# From a real 315p landing: ~1.5 m/s sink, then the ship rebounded upward for a few frames.
TOUCHDOWN = {
    "soft_sink": 0.3, "hard_sink": 6.5,   # m/s: below soft = softest impact, at/above hard = hardest
    "curve": 0.6,                         # <1 = front-loaded: normal landings keep their punch,
                                          #   the top of the range is saved for real slams
    "direction": +1,                      # +1 = impact pushes the stick forward (away from the hand),
                                          # -1 = pulls it back into the palm. Rebound/bottom-out follow.
    "soft": 1800, "hard": 6000,           # impact magnitude range
    "impact_ms": (45, 110),               # impact length grows with sink: same peak, more weight
    "rebound": 0.4,                       # rebound = 40% of the impact, pulled back
    "rebound_delay_ms": 110, "rebound_ms": 40,
    "double": {                           # two struts touching at slightly different times (bench keys 5/6)
        "offset_ms": 90,                  #   gap between the two strut hits
        "first": 0.6,                     #   pitch: first strut = 60% of the impact, then the full impact
        "roll": 0.6,                      #   roll: each side jolt = 60% of the impact (roll axis, untested)
    },
    "bottom_out_above_sink": 5.0,         # slams only: struts run out of travel -> a second hit
    "bottom_out": (0.7, 70, 80),          #   (fraction of impact, delay after rebound ms, duration ms)
    "shudder_above_sink": 2.0,            # hard landings only: a shudder that grows with the sink rate
    "shudder": (1500, 80, 350),           #   at shudder_above_sink: (magnitude, period ms, duration ms)
    "shudder_max": (3000, 110, 1100),     #   at shudder_max_sink and beyond (slower, longer, stronger)
    "shudder_max_sink": 9.0,              #   m/s; it ends by itself either way
    "window_s": 0.6,                      # how far back to look for the sink rate
    "cooldown_s": 0.6,                    # bounces closer together than this count as one
}
LIFTOFF = (0, 40)    # (magnitude, ms) when the ship leaves the ground; 0 = off

# BUFFET: VTOL "flaps down" feel. Driven by dynamic pressure q = 0.5 x air density x speed^2 (Pa).
# Nothing in space (no air) or in a slow hover; grows as you push VTOL mode fast in thick air.
# For scale at sea-level density (~1.2): 50 m/s ~ 1,500 Pa, 100 m/s ~ 6,000 Pa, 180 m/s ~ 19,500 Pa.
BUFFET = {
    "q_start": 1500.0, "q_full": 20000.0,   # Pa: buffet starts / reaches full strength
    "min": 300, "max": 1600,                # magnitude range
    "period_ms": (110, 70),                 # ~9 Hz when light -> ~14 Hz when strong
    "jitter": 0.25,                         # random +/-25% strength wobble, for a turbulent feel
    "moving_factor": 0.5,                   # while VTOL is deploying/retracting
    "update_s": 0.2,                        # how often the strength is updated
}
# HOVER: VTOL engine/duct stress near the ground (creative license: ground effect).
# Strongest when hovering low and slow; nothing when landed, high up, or flying fast.
HOVER = {
    "alt_full": 3.0, "alt_zero": 40.0,      # m radar altitude: full stress at/below alt_full, none above alt_zero
    "curve": 1.5,                           # >1 = builds more steeply in the last few metres
    "speed_fade": (30.0, 120.0),            # m/s: full below the first, gone by the second (airflow takes over)
    "max": 1100,                            # magnitude at full stress
    "period_ms": 50,                        # ~20 Hz engine thrum
}
BUFFET_REARM_S = 5.0     # re-arm the base-side auto-stop this often while buffeting

# BOOST: engine rumble while boost is actually burning. Driven by boost.output (0-1, the game ramps it
# up/down itself) and gated on boost.reserves > 0 - an empty tank cuts it dead.
BOOST = {
    "min": 300, "max": 1400,                # magnitude at output ~0 / output 1.0
    "period_ms": (45, 28),                  # ~22 Hz hum at low output -> ~35 Hz rumble at full
    "on_above": 0.02,                       # output below this = off
    "low_reserve": 0.25,                    # below this reserve fraction it gets rough
    "rough_jitter": 0.35,                   #   random +/-35% strength wobble when nearly empty
    "jitter": 0.08,                         # a little wobble always, so it doesn't feel synthetic
    "update_s": 0.1,
    "roll_dir_x": 0,                        # 0 = pitch only. EXPERIMENTAL: e.g. 3000 adds a sideways share
                                            # (sin 30deg = half). Untested on Periodic effects.
}
BOOST_REARM_S = 5.0

# SURGE: acceleration load in the hand while boosting. Speeding up pulls the stick back (everything in
# the cockpit lags), slowing down - e.g. space brake - pushes it forward. Telemetry has no thrust
# direction, so this uses the change in speed: right for forward boost and braking, wrong-ish for
# e.g. a vertical boost climb. Held force on its own slot, refreshed like the VTOL swing.
SURGE = {
    "boost_only": True,                     # only while boost is burning (fades out after)
    "per_ms2": 25,                          # force per m/s^2 of acceleration
    "max": 1500,                            # cap (~60 m/s^2 = ~6 G reaches it)
    "deadband": 2.0,                        # m/s^2 ignored (hover wobble, IFCS noise)
    "window_s": 0.25,                       # acceleration measured over this window
    "smooth": 0.3,                          # 0-1 per update: how fast the force follows (lower = softer)
    "jump_limit": 300.0,                    # m/s^2 above this = reference-frame switch / glitch: ignored
    "refresh_s": 0.08,
}
SURGE_CAP = 2500

PULSE_CAP = 6000          # nothing above this is ever sent as a pulse
PULSE_MAX_MS = 150
VIBE_CAP = 3000           # nothing above this is ever sent as a vibration
VIBE_SAFETY_MS = 8000     # vibration ends on its own after this, even if a "stop" is lost

ROLL_DIR_X = 9000         # roll share = sin(directionX): 9000 -> full roll; + magnitude = LEFT
ROLL_DIR_Y = 9000         # pitch share = cos(directionY): 9000 -> no pitch

CMD_PERIODIC = 606
EFFECT_TYPE_SINE = 4
AXIS_Y_WITH_DIRECTION = 6   # Periodic enableAxis bitmask: Y (2) + DirectionEnable (4); bench-tested


def moza_cockpit_running():
    """True/False if a MOZA Cockpit process is found, None if we can't tell (not Windows, tasklist failed).

    Bench-proven 2026-12-04: with MOZA Cockpit closed, every FFB command still returns NO_ERROR but
    the base produces no force. So warn loudly at startup.
    """
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             timeout=5).stdout.lower()
    except Exception:
        return None
    for line in out.splitlines():
        name = line.split(",")[0].strip('"').replace(" ", "")
        if "moza" in name and "cockpit" in name:
            return True
    return False


def warn_if_no_cockpit():
    if moza_cockpit_running() is False:
        print("WARNING: MOZA Cockpit doesn't seem to be running. Without it the base accepts every\n"
              "         command but produces NO force. Start MOZA Cockpit, then run this again.")


def feel_key(component, old, new):
    effect = ge.EFFECTS.get((old, new)) if old and new else None
    if effect is None:
        return None
    if effect == "BUMP":
        return (component, "BUMP")
    if component == "gear":
        return ("gear", "THUMP_DOWN" if new == "DEPLOYED" else "THUMP_UP")
    return (component, "THUMP")


class FlightBase:
    """Six effect slots on the AB6, set up once and reused."""

    def __init__(self, dll, pulse_slot=64, vibe_slot=65, sdk_log=False, buffet_slot=66, hold_slot=67,
                 boost_slot=69, surge_slot=70):
        self.sdk = mp.load_sdk(dll)
        mb.add_signatures(self.sdk)
        if sdk_log:
            mp.enable_english_log(self.sdk)
        self.handle = C.c_void_p()
        self.pulse_slot = 0
        self.vibe_slot = 0
        self.buffet_slot = 0
        self.hold_slot = 0
        self.boost_slot = 0
        self.surge_slot = 0
        self.initialized = False
        try:
            self._open(pulse_slot, vibe_slot, buffet_slot, hold_slot, boost_slot, surge_slot)
        except Exception:
            self.close()   # don't leave the SDK half-open if setup fails
            raise

    def _register(self, effect_type, slot, label):
        rc, reply = mb.send(self.sdk, self.handle, mb.CMD_NEW_EFFECT, [effect_type, slot], label)
        got = mb.first_int(reply) if rc == 0 else 0
        if not got:
            raise RuntimeError(f"{label} registration failed.")
        return got

    def _open(self, pulse_slot, vibe_slot, buffet_slot, hold_slot, boost_slot, surge_slot):
        if self.sdk.Moza_Initialize() != 0:
            raise RuntimeError("Moza_Initialize failed (is MOZA Cockpit running?). Try moza_probe.py.")
        self.initialized = True
        base = None
        for _ in range(30):
            n = C.c_uint32(0)
            self.sdk.Moza_DeviceGetList(None, C.byref(n))
            if n.value:
                buf = (mp.DeviceInfo * n.value)()
                if self.sdk.Moza_DeviceGetList(buf, C.byref(n)) == 0:
                    base = next((d for d in buf[: n.value] if d.category == mp.DC_AS
                                 and d.type & mp.DT_AS_FLIGHTBASE and d.state == mp.DS_NORMAL), None)
                    if base:
                        break
            time.sleep(0.1)
        if base is None:
            raise RuntimeError("Flight base not found.")
        if self.sdk.Moza_DeviceOpen(base.id, C.byref(self.handle)) != 0:
            raise RuntimeError("Could not open the flight base.")
        mb.send(self.sdk, self.handle, mb.CMD_CONTROL, [mb.CONTROL_START_CALC], "Control(start calculation)")
        self.pulse_slot = self._register(mb.EFFECT_TYPE_CONSTANT, pulse_slot, "NewEffect(constant)")
        self.vibe_slot = self._register(EFFECT_TYPE_SINE, vibe_slot, "NewEffect(sine)")
        self.buffet_slot = self._register(EFFECT_TYPE_SINE, buffet_slot, "NewEffect(sine, buffet)")
        self.hold_slot = self._register(mb.EFFECT_TYPE_CONSTANT, hold_slot, "NewEffect(constant, hold)")
        self.boost_slot = self._register(EFFECT_TYPE_SINE, boost_slot, "NewEffect(sine, boost)")
        self.surge_slot = self._register(mb.EFFECT_TYPE_CONSTANT, surge_slot, "NewEffect(constant, surge)")
        # (A zero-strength warm-up pulse was tried here on 2026-12-04 and removed: in the axis probe,
        #  runs with a warm-up lost most pulses, runs without it lost only the first.)
        print(f"MOZA ready: {base.name.decode(errors='replace')!r}, pulse slot {self.pulse_slot}, "
              f"vibration slot {self.vibe_slot}, buffet slot {self.buffet_slot}, hold slot {self.hold_slot}, "
              f"boost slot {self.boost_slot}, surge slot {self.surge_slot}")

    def _send(self, cmd, args, label):
        mb.send(self.sdk, self.handle, cmd, args, label, verbose=False)

    def pulse(self, magnitude, duration_ms, axis="y"):
        """axis "y" = pitch (the original, in-game-proven format), "x" = roll.

        Model from moza_axis_probe rounds 1-4 (2026-12-04, fits all results but one):
            pitch force = magnitude * cos(directionY / 100 deg)   (enableY)
            roll force  = magnitude * sin(directionX / 100 deg)   (enableX), positive = LEFT
        Pitch: [0, 1, 1, 0, 0] - unchanged, positive magnitude = forward.
        Roll:  [1, 1, 1, 9000, 9000] - directionY 9000 zeroes pitch, directionX 9000 = full roll;
               positive magnitude = left, negative = right. (Felt pure LEFT on the bench.)
        """
        magnitude = max(-PULSE_CAP, min(PULSE_CAP, int(magnitude)))
        duration_ms = max(1, min(PULSE_MAX_MS, int(duration_ms)))
        if axis == "x":
            args = [self.pulse_slot, magnitude, duration_ms, 1, 1, 1, ROLL_DIR_X, ROLL_DIR_Y]
        else:
            args = [self.pulse_slot, magnitude, duration_ms, 0, 1, 1, 0, 0]
        self._send(mb.CMD_CONSTANT, args, "Constant")
        self._send(mb.CMD_EFFECT_OP, [self.pulse_slot, mb.OP_START], "Start pulse")

    def vibrate(self, magnitude, period_ms):
        magnitude = max(0, min(VIBE_CAP, int(magnitude)))
        period_ms = max(5, min(200, int(period_ms)))
        self._send(CMD_PERIODIC, [self.vibe_slot, magnitude, 0, 0, period_ms, VIBE_SAFETY_MS,
                                  AXIS_Y_WITH_DIRECTION, 0, 0], "Periodic")
        self._send(mb.CMD_EFFECT_OP, [self.vibe_slot, mb.OP_START], "Start vibration")

    def update_vibration(self, magnitude, period_ms):
        """Change a running vibration without restarting it."""
        magnitude = max(0, min(VIBE_CAP, int(magnitude)))
        period_ms = max(5, min(200, int(period_ms)))
        self._send(CMD_PERIODIC, [self.vibe_slot, magnitude, 0, 0, period_ms, VIBE_SAFETY_MS,
                                  AXIS_Y_WITH_DIRECTION, 0, 0], "Periodic update")

    def shudder(self, magnitude, period_ms, duration_ms):
        """Short vibration that ends by itself (used when no gear vibration is running)."""
        magnitude = max(0, min(VIBE_CAP, int(magnitude)))
        period_ms = max(5, min(200, int(period_ms)))
        duration_ms = max(1, min(1000, int(duration_ms)))
        self._send(CMD_PERIODIC, [self.vibe_slot, magnitude, 0, 0, period_ms, duration_ms,
                                  AXIS_Y_WITH_DIRECTION, 0, 0], "Periodic shudder")
        self._send(mb.CMD_EFFECT_OP, [self.vibe_slot, mb.OP_START], "Start shudder")

    def buffet(self, magnitude, period_ms, start):
        """Set the buffet's strength; start=True (re)starts it and re-arms the auto-stop."""
        magnitude = max(0, min(VIBE_CAP, int(magnitude)))
        period_ms = max(5, min(200, int(period_ms)))
        self._send(CMD_PERIODIC, [self.buffet_slot, magnitude, 0, 0, period_ms, VIBE_SAFETY_MS,
                                  AXIS_Y_WITH_DIRECTION, 0, 0], "Periodic buffet")
        if start:
            self._send(mb.CMD_EFFECT_OP, [self.buffet_slot, mb.OP_START], "Start buffet")

    def hold(self, magnitude):
        """Held force on its own slot. Lasts HOLD_MS, so it fades out by itself unless re-sent."""
        magnitude = max(-HOLD_CAP, min(HOLD_CAP, int(magnitude)))
        self._send(mb.CMD_CONSTANT, [self.hold_slot, magnitude, HOLD_MS, 0, 1, 1, 0, 0], "Constant hold")
        self._send(mb.CMD_EFFECT_OP, [self.hold_slot, mb.OP_START], "Start hold")

    def stop_hold(self):
        self._send(mb.CMD_EFFECT_OP, [self.hold_slot, mb.OP_STOP], "Stop hold")

    def boost(self, magnitude, period_ms, start, roll_dir_x=0):
        """Boost rumble on its own slot; start=True (re)starts it and re-arms the auto-stop."""
        magnitude = max(0, min(VIBE_CAP, int(magnitude)))
        period_ms = max(5, min(200, int(period_ms)))
        # Periodic enableAxis is packed: X=1, Y=2, direction=4. Roll share via directionX (untested).
        axis, dir_x = (7, int(roll_dir_x)) if roll_dir_x else (AXIS_Y_WITH_DIRECTION, 0)
        self._send(CMD_PERIODIC, [self.boost_slot, magnitude, 0, 0, period_ms, VIBE_SAFETY_MS,
                                  axis, dir_x, 0], "Periodic boost")
        if start:
            self._send(mb.CMD_EFFECT_OP, [self.boost_slot, mb.OP_START], "Start boost")

    def surge(self, magnitude):
        """Held pitch force for acceleration load. Lasts HOLD_MS, so it fades out unless re-sent."""
        magnitude = max(-SURGE_CAP, min(SURGE_CAP, int(magnitude)))
        self._send(mb.CMD_CONSTANT, [self.surge_slot, magnitude, HOLD_MS, 0, 1, 1, 0, 0], "Constant surge")
        self._send(mb.CMD_EFFECT_OP, [self.surge_slot, mb.OP_START], "Start surge")

    def stop_surge(self):
        self._send(mb.CMD_EFFECT_OP, [self.surge_slot, mb.OP_STOP], "Stop surge")

    def stop_boost(self):
        self._send(mb.CMD_EFFECT_OP, [self.boost_slot, mb.OP_STOP], "Stop boost")

    def stop_buffet(self):
        self._send(mb.CMD_EFFECT_OP, [self.buffet_slot, mb.OP_STOP], "Stop buffet")

    def stop_vibration(self):
        self._send(mb.CMD_EFFECT_OP, [self.vibe_slot, mb.OP_STOP], "Stop vibration")

    def close(self):
        try:
            if self.handle.value:
                for slot in (self.surge_slot, self.boost_slot, self.hold_slot, self.buffet_slot,
                             self.vibe_slot, self.pulse_slot):
                    if slot:
                        self._send(mb.CMD_EFFECT_OP, [slot, mb.OP_STOP], "Stop")
                        self._send(mb.CMD_EFFECT_OP, [slot, mb.OP_FREE], "Free")
        finally:
            if self.handle.value:
                self.sdk.Moza_DeviceClose(self.handle)
            if self.initialized:
                self.sdk.Moza_Shutdown()
            print("MOZA slots freed, SDK shut down.")


class Feel:
    """Turns transitions into pulses and vibration. Prints what it does; base=None means dry run."""

    def __init__(self, base, scale, log):
        self.base = base
        self.scale = scale
        self.log = log
        self.moving = {}        # component -> {"start": t, "ship": class_name}
        self.learned = {}       # (ship, component) -> measured travel seconds
        self.vibe_sent = None   # (magnitude, period) currently playing, or None
        self.buffet_on = False
        self.buffet_last_update = -1e9
        self.buffet_last_start = -1e9
        self.buffet_source = None
        self.vtol_ships = set()   # ships where the game has shown a real VTOL transition this session
        self.hold_on = False      # VTOL swing force currently being held
        self.hold_last = -1e9
        self.boost_on = False
        self.boost_active = False
        self.boost_last_update = -1e9
        self.boost_last_start = -1e9
        self.boost_rough = False
        self.speeds = []           # (time, speed) for the acceleration window
        self.surge_force = 0.0     # smoothed force being held (+ = forward)
        self.surge_on = False
        self.surge_last = -1e9

    def _verb(self):
        return "" if self.base else "would "

    def _pulse(self, magnitude, duration, label, axis="y"):
        magnitude = int(magnitude * self.scale)
        if not magnitude:
            return
        if self.base:
            self.base.pulse(magnitude, duration, axis)
        self.log(f"       -> {self._verb()}pulse {label} {magnitude} / {duration} ms"
                 + (" (roll axis)" if axis == "x" else ""))

    def lock(self, component, state):
        magnitude, duration = LOCK[(component, state)]
        self._pulse(magnitude, duration, f"LOCK {state}")

    def reverse(self, component):
        magnitude, duration = REVERSE[component]
        self._pulse(magnitude, duration, "REVERSE")

    def doors(self, component):
        for i, (magnitude, duration, pause) in enumerate(DOORS[component]):
            self._pulse(magnitude, duration, f"DOORS{i + 1}")
            if pause:
                time.sleep((duration + pause) / 1000)   # short (~0.1 s); the stream buffers meanwhile

    def touchdown(self, sink, double=None):
        """double = None, "pitch" (strut, then full weight) or "roll" (left strut, right strut, weight)."""
        td = TOUCHDOWN
        f = min(1.0, max(0.0, (sink - td["soft_sink"]) / (td["hard_sink"] - td["soft_sink"]))) ** td["curve"]
        impact = (td["soft"] + f * (td["hard"] - td["soft"])) * td["direction"]
        lo_ms, hi_ms = td["impact_ms"]
        impact_ms = int(lo_ms + f * (hi_ms - lo_ms))
        slam = sink > td["bottom_out_above_sink"]
        kind = ("slammed" if slam else "hard" if sink > td["shudder_above_sink"]
                else "normal" if sink > 0.8 else "soft")
        self.log(f"       touchdown, sink {sink:.2f} m/s ({kind})" + (f", double ({double})" if double else ""))
        dbl = td["double"]
        gap = dbl["offset_ms"]
        if double == "pitch":
            self._pulse(impact * dbl["first"], min(int(impact_ms * 0.7), gap - 10), "STRUT 1")
            time.sleep(gap / 1000)
        elif double == "roll":
            side = abs(impact) * dbl["roll"]
            hit = min(impact_ms, gap - 10)
            self._pulse(side, hit, "STRUT L", axis="x")
            time.sleep(gap / 1000)
            self._pulse(-side, hit, "STRUT R", axis="x")
            time.sleep((hit + 10) / 1000)
        self._pulse(impact, impact_ms, "TOUCHDOWN")
        # Short sleeps (~0.1 s each) keep the hits in rhythm; the stream buffers meanwhile.
        after = impact_ms
        if td["rebound"]:
            time.sleep((after + td["rebound_delay_ms"]) / 1000)
            self._pulse(-impact * td["rebound"], td["rebound_ms"], "REBOUND")
            after = td["rebound_ms"]
        if slam:
            frac, delay, ms = td["bottom_out"]
            time.sleep((after + delay) / 1000)
            self._pulse(impact * frac, ms, "BOTTOM-OUT")
        if sink > td["shudder_above_sink"] and not self.moving:
            g = min(1.0, (sink - td["shudder_above_sink"]) / (td["shudder_max_sink"] - td["shudder_above_sink"]))
            lo, hi = td["shudder"], td["shudder_max"]
            magnitude, period, duration = (int(a + g * (b - a)) for a, b in zip(lo, hi))
            magnitude = int(magnitude * self.scale)
            if magnitude:
                if self.base:
                    self.base.shudder(magnitude, period, duration)
                self.log(f"       -> {self._verb()}shudder {magnitude} @ {1000 // period} Hz for {duration} ms")

    def liftoff(self):
        magnitude, duration = LIFTOFF
        if magnitude:
            self._pulse(magnitude, duration, "LIFTOFF")

    def _expected(self, component, ship):
        return self.learned.get((ship, component), TRAVEL_GUESS_S[component])

    def _target(self, now):
        """Strongest current vibration over all travelling components, ramped by progress."""
        best = None
        for component, m in self.moving.items():
            base_mag, period = STRUT[component]
            progress = min(1.0, (now - m["start"]) / self._expected(component, m["ship"]))
            lo, hi = RAMP[component]
            factor = lo + (hi - lo) * progress
            magnitude = int(base_mag * factor * self.scale)
            if magnitude and (best is None or magnitude > best[0]):
                best = (magnitude, period)
        return best

    def _swing(self, now):
        """VTOL swing: a held force shaped 0 -> max -> 0 over the travel. Called from tick()."""
        s = VTOL_SWING
        m = self.moving.get("vtol")
        if m is None or not s["max"]:
            if self.hold_on:
                if self.base:
                    self.base.stop_hold()
                self.log(f"       -> {self._verb()}stop VTOL swing")
                self.hold_on = False
            return
        if now - self.hold_last < s["refresh_s"]:
            return
        length = m.get("swing_len") or self._expected("vtol", m["ship"])
        progress = min(1.0, max(0.0, (now - m["swing_start"]) / length))
        direction = s["retract"] if m.get("state") == "RETRACTING" else s["deploy"]
        magnitude = int(s["max"] * math.sin(math.pi * progress) * direction * self.scale)
        if self.base:
            self.base.hold(magnitude)
        if not self.hold_on:
            self.log(f"       -> {self._verb()}VTOL swing {'back' if direction < 0 else 'forward'}, "
                     f"peak {int(s['max'] * self.scale)} over {length:.2f} s")
        self.hold_on = True
        self.hold_last = now

    def tick(self, now):
        """Call every frame: keeps the vibration's build-up and the VTOL swing going."""
        self._swing(now)
        target = self._target(now) if self.moving else None
        if target is None:
            if self.vibe_sent is not None:
                if self.base:
                    self.base.stop_vibration()
                self.log(f"       -> {self._verb()}stop vibration")
                self.vibe_sent = None
            return
        if self.vibe_sent is None:
            if self.base:
                self.base.vibrate(*target)
            comp = max(self.moving, key=lambda c: STRUT[c][0])
            m = self.moving[comp]
            peak = int(STRUT[comp][0] * RAMP[comp][1] * self.scale)
            learned = (m["ship"], comp) in self.learned
            self.log(f"       -> {self._verb()}vibrate {target[0]}->{peak} @ {1000 // target[1]} Hz over "
                     f"{self._expected(comp, m['ship']):.2f} s ({'learned' if learned else 'guess'})")
            self.vibe_sent = target
        elif abs(target[0] - self.vibe_sent[0]) >= 30 or target[1] != self.vibe_sent[1]:
            if self.base:
                self.base.update_vibration(*target)
            self.vibe_sent = target

    def travel_started(self, component, now, ship, reversal=False, state=None):
        """state = DEPLOYING / RETRACTING (sets the VTOL swing direction)."""
        if component not in self.moving:
            self.moving[component] = {"start": now, "ship": ship, "reversed": False,
                                      "state": state, "swing_start": now, "swing_len": None}
        m = self.moving[component]
        if reversal:
            m["reversed"] = True   # this cycle's time won't be learned
            # Swing back over roughly the distance already travelled, in the new direction
            m["swing_len"] = max(0.3, now - m["swing_start"])
            m["swing_start"] = now
            m["state"] = state or m["state"]
            self.hold_last = -1e9
        self.tick(now)

    def travel_ended(self, component, now, completed=False):
        m = self.moving.pop(component, None)
        if m is None:
            return
        if completed and m["ship"] and not m["reversed"]:
            travel = now - m["start"]
            if 0.3 < travel < 15:
                if self.learned.get((m["ship"], component)) is None:
                    self.log(f"       learned {m['ship']} {component} travel: {travel:.2f} s")
                self.learned[(m["ship"], component)] = travel
        self.tick(now)

    def stop_all(self, now):
        self.moving.clear()
        self.tick(now)
        self.buffet(now, None, 0.0, 0.0)
        self.boost(now, 0.0, 0.0)
        self.speeds.clear()
        self.surge_force = 0.0
        self._surge_send(now, force_stop=True)

    def surge(self, now, speed):
        """Call every frame (after boost()) with the ship's speed. Acceleration load while boosting."""
        s = SURGE
        self.speeds.append((now, speed))
        self.speeds = [(t, v) for t, v in self.speeds if now - t <= s["window_s"]]
        accel = 0.0
        if len(self.speeds) >= 2:
            (t0, v0), (t1, v1) = self.speeds[0], self.speeds[-1]
            if t1 - t0 >= 0.05:
                accel = (v1 - v0) / (t1 - t0)
        if abs(accel) > s["jump_limit"]:              # frame switch at the atmosphere edge etc.
            self.speeds = [(now, speed)]
            accel = 0.0
        if abs(accel) < s["deadband"]:
            accel = 0.0
        allowed = self.boost_active or not s["boost_only"]
        target = 0.0
        if allowed and accel:
            target = max(-s["max"], min(s["max"], -accel * s["per_ms2"])) * self.scale   # speeding up = pull back
        if now - self.surge_last < s["refresh_s"]:
            return
        self.surge_force += (target - self.surge_force) * s["smooth"]
        if abs(self.surge_force) < 25 and target == 0.0:
            self.surge_force = 0.0
        self._surge_send(now, accel=accel)

    def _surge_send(self, now, accel=0.0, force_stop=False):
        if force_stop or self.surge_force == 0.0:
            if self.surge_on:
                if self.base:
                    self.base.stop_surge()
                self.log(f"       -> {self._verb()}acceleration load off")
                self.surge_on = False
            self.surge_last = now
            return
        if self.base:
            self.base.surge(self.surge_force)
        if not self.surge_on:
            self.log(f"       -> {self._verb()}acceleration load: {accel:+.0f} m/s^2 -> stick "
                     f"{'back' if self.surge_force < 0 else 'forward'}")
        self.surge_on = True
        self.surge_last = now

    def boost(self, now, output, reserves):
        """Call every frame with boost.output (0-1) and boost.reserves (0-1)."""
        bo = BOOST
        active = output > bo["on_above"] and reserves > 0.001
        self.boost_active = active
        if not active:
            if self.boost_on:
                if self.base:
                    self.base.stop_boost()
                why = "tank empty" if output > bo["on_above"] else "released"
                self.log(f"       -> {self._verb()}boost rumble off ({why})")
                self.boost_on = False
                self.boost_rough = False
            return
        if now - self.boost_last_update < bo["update_s"]:
            return
        self.boost_last_update = now
        out = min(1.0, output)
        rough = reserves < bo["low_reserve"]
        jitter = bo["rough_jitter"] if rough else bo["jitter"]
        magnitude = (bo["min"] + out * (bo["max"] - bo["min"])) * self.scale
        magnitude *= 1.0 + random.uniform(-jitter, jitter)
        lo, hi = bo["period_ms"]
        period = lo + out * (hi - lo)
        start = not self.boost_on or now - self.boost_last_start >= BOOST_REARM_S
        if self.base:
            self.base.boost(magnitude, period, start, bo["roll_dir_x"])
        if not self.boost_on:
            self.log(f"       -> {self._verb()}boost rumble on: output {out:.2f}, reserves {reserves:.2f}, "
                     f"~{int(magnitude)} @ {1000 // int(period)} Hz"
                     + (f", roll share {bo['roll_dir_x']}" if bo["roll_dir_x"] else ""))
        elif rough and not self.boost_rough:
            self.log(f"       -> {self._verb()}boost running low (reserves {reserves:.2f}): rough")
        self.boost_rough = rough
        if start:
            self.boost_last_start = now
        self.boost_on = True

    def buffet(self, now, vtol, density, speed, radar_alt=1e9, landed=False):
        """Call every frame. VTOL-mode stress: ground-effect thrum (low and slow) + airflow buffet (fast)."""
        b, h = BUFFET, HOVER
        factor = {"DEPLOYED": 1.0, "DEPLOYING": b["moving_factor"], "RETRACTING": b["moving_factor"]}.get(vtol, 0.0)
        # Airflow buffet from dynamic pressure
        q = 0.5 * max(0.0, density) * speed * speed
        f_air = min(1.0, max(0.0, (q - b["q_start"]) / (b["q_full"] - b["q_start"])))
        air_mag = (b["min"] + f_air * (b["max"] - b["min"])) if f_air > 0 else 0.0
        air_period = b["period_ms"][0] + f_air * (b["period_ms"][1] - b["period_ms"][0])
        # Ground-effect thrum from radar altitude, faded out by speed
        hover_mag = 0.0
        if not landed and 0.0 <= radar_alt < h["alt_zero"]:
            closeness = min(1.0, (h["alt_zero"] - radar_alt) / (h["alt_zero"] - h["alt_full"]))
            lo, hi = h["speed_fade"]
            slow = min(1.0, max(0.0, (hi - speed) / (hi - lo)))
            hover_mag = h["max"] * (closeness ** h["curve"]) * slow
        # Combine: the stronger one leads (and sets the rhythm), the other adds a bit
        if factor == 0.0 or max(air_mag, hover_mag) <= 0.0:
            if self.buffet_on:
                if self.base:
                    self.base.stop_buffet()
                self.log(f"       -> {self._verb()}VTOL stress off")
                self.buffet_on = False
            return
        if now - self.buffet_last_update < b["update_s"]:
            return
        self.buffet_last_update = now
        lead, other = max(air_mag, hover_mag), min(air_mag, hover_mag)
        source = "airflow" if air_mag >= hover_mag else "ground effect"
        period = air_period if air_mag >= hover_mag else h["period_ms"]
        magnitude = (lead + 0.3 * other) * factor * self.scale
        magnitude *= 1.0 + random.uniform(-b["jitter"], b["jitter"])
        start = not self.buffet_on or now - self.buffet_last_start >= BUFFET_REARM_S
        if self.base:
            self.base.buffet(magnitude, period, start)
        if not self.buffet_on or source != getattr(self, "buffet_source", None):
            detail = f"{radar_alt:.1f} m, {speed:.0f} m/s" if source == "ground effect" else f"q {q:,.0f} Pa"
            self.log(f"       -> {self._verb()}VTOL stress: {source} ({detail}), ~{int(magnitude)} @ {1000 // int(period)} Hz")
        self.buffet_source = source
        if start:
            self.buffet_last_start = now
        self.buffet_on = True


class LandingTracker:
    """Watches is_landed and recent vertical speed; reports touchdowns (with sink rate) and liftoffs."""

    def __init__(self):
        self.prev = None
        self.vsi = []          # (time, vertical speed) while airborne
        self.last_touch = -1e9

    def reset(self):
        self.prev = None
        self.vsi.clear()

    def update(self, frame, now):
        """Returns ("touchdown", sink), ("liftoff", None) or None."""
        if not frame.HasField("vehicle") or not frame.vehicle.state.HasField("flight"):
            self.reset()
            return None
        flight = frame.vehicle.state.flight
        landed = flight.state.is_landed
        vs = flight.instruments.vertical_speed_indicator
        window = TOUCHDOWN["window_s"]
        if not landed:
            self.vsi.append((now, vs))
            self.vsi = [(t, v) for t, v in self.vsi if now - t <= window]
        result = None
        if self.prev is False and landed:
            sink = max([-v for _, v in self.vsi] + [0.0])
            if now - self.last_touch >= TOUCHDOWN["cooldown_s"]:
                result = ("touchdown", sink)
            self.last_touch = now
            self.vsi.clear()
        elif self.prev is True and not landed:
            result = ("liftoff", None)
        self.prev = landed
        return result


def run(address, feel):
    tp.require()
    stub = tp.pb_grpc.GameTelemetryServiceStub(tp.grpc.insecure_channel(address))
    trackers = [ge.Tracker("gear"), ge.Tracker("vtol")]
    landing = LandingTracker()
    start = time.monotonic()
    now = start
    last_frame = None

    def log(msg):
        print(f"{ge.stamp(now, start)} {msg}")

    feel.log = log
    print(f"Connecting to {address} ... (Ctrl+C to stop)")
    for frame in stub.TelemetryStream(tp.pb.TelemetryStreamRequest()):
        now = time.monotonic()
        if last_frame is None:
            log("first frame received")
        elif now - last_frame > ge.STALE_AFTER_S:
            log(f"stream was silent {now - last_frame:.1f} s, state reset")
            feel.stop_all(now)
            landing.reset()
            for t in trackers:
                t.reset()
        last_frame = now

        for event in frame.events.events:
            name = tp.pb.GameEvent.GameEventType.Name(event.type).removeprefix("GAME_EVENT_TYPE_")
            log(f"event  {name}")

        ship = frame.vehicle.state.class_name if frame.HasField("vehicle") else ""
        for t in trackers:
            old = t.prev
            current = ge.read_component(frame, t.label)
            key = feel_key(t.label, old, current)
            for line in t.update(current, now):
                log(line)
            if key and t.label == "vtol" and ship and ship not in feel.vtol_ships:
                feel.vtol_ships.add(ship)
                log(f"       {ship}: real VTOL transitions seen, VTOL effects enabled")
            if key and key[1] == "BUMP":
                if old in ge.MOVING:
                    feel.reverse(t.label)     # reversal mid-travel: single bump
                else:
                    feel.doors(t.label)       # start from rest: "duh-dum"
                feel.travel_started(t.label, now, ship, reversal=old in ge.MOVING, state=current)
            elif key:                         # LOCK: travel finished
                feel.travel_ended(t.label, now, completed=True)
                feel.lock(t.label, current)
            elif current is None or current not in ge.MOVING:
                feel.travel_ended(t.label, now)   # left the seat, lost the field, etc.
        if frame.HasField("vehicle") and frame.vehicle.state.HasField("flight"):
            inst = frame.vehicle.state.flight.instruments
            # VTOL stress only for ships whose VTOL state is real (some report a static DEPLOYED)
            vtol = ge.read_component(frame, "vtol") if ship in feel.vtol_ships else None
            feel.buffet(now, vtol, inst.atmospheric_density, inst.speed,
                        inst.radar_altitude, frame.vehicle.state.flight.state.is_landed)
            feel.boost(now, inst.boost.output, inst.boost.reserves)
            feel.surge(now, inst.speed)
        else:
            feel.buffet(now, None, 0.0, 0.0)
            feel.boost(now, 0.0, 0.0)
            feel.surge(now, 0.0)
        event = landing.update(frame, now)
        if event and event[0] == "touchdown":
            feel.touchdown(event[1])
        elif event:
            log("liftoff")
            feel.liftoff()
        feel.tick(now)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--address", default="127.0.0.1:2942")
    ap.add_argument("--dll", default=mp.DEFAULT_DLL)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every magnitude (0.1-1.5)")
    ap.add_argument("--dry-run", action="store_true", help="don't touch the MOZA, just print")
    ap.add_argument("--sdk-log", action="store_true", help="show MOZA's internal log, in English")
    ap.add_argument("--no-quiet", action="store_true", help="let MOZA's DLL print to the console as before")
    args = ap.parse_args()
    if not 0.1 <= args.scale <= 1.5:
        sys.exit("--scale must be 0.1-1.5")

    base = None
    feel = None
    try:
        tp.require()                     # telemetry stubs present? (fail before touching the base)
        if not args.dry_run:
            warn_if_no_cockpit()
            if not args.no_quiet:
                mp.silence_native_console()
            base = FlightBase(args.dll, sdk_log=args.sdk_log)
        feel = Feel(base, args.scale, print)
        run(args.address, feel)
    except KeyboardInterrupt:
        print("stopped")
    except tp.RpcError as e:
        print(f"gRPC error: {e.code().name}: {e.details()}  (is the game running and spawned in?)")
    except RuntimeError as e:
        print(f"Error: {e}")
    finally:
        if base:
            base.close()


if __name__ == "__main__":
    main()
