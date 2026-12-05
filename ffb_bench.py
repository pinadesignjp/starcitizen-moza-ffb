"""FFB test bench: play every gear_ffb effect on the AB6 from a keypress menu. No game needed.

Uses the same Feel / FlightBase code and the same tuning tables as gear_ffb.py, so what you
feel here is what you get in game. Edit the tables at the top of gear_ffb.py, restart the
bench, press the key again.

Run (MOZA Cockpit running, game NOT in a seat, hand resting lightly on the stick):
    py ffb_bench.py
    py ffb_bench.py --dry-run           # no MOZA, just prints what would happen
    py ffb_bench.py --scale 0.5         # everything half strength while trying things out
    py ffb_bench.py --gear-s 4.3 --vtol-s 1.6    # travel times (default: Connie)
    py ffb_bench.py --flip-touchdown    # touchdown hits pull back instead of push forward
    py ffb_bench.py --double-ms 140 --double-sink 3   # double bump: wider gap, harder landing
    py ffb_bench.py --boost-roll 3000   # boost rumble with a sideways share (experimental)
    py ffb_bench.py --boost-max 2000 --surge-per 35   # stronger rumble / stronger acceleration push
    py ffb_bench.py --no-surge          # boost rumble only, to compare

Keys (case matters):
    g / G   gear down / gear up             v / V   VTOL deploy / retract
    r       gear reversal mid-travel        R       VTOL reversal mid-travel
    c       compare: gear down, pause, VTOL deploy (the "do they feel different?" test)
    1 2 3 4 touchdown: feather 0.5 / normal 1.5 / firm 3 / slammed 8 m/s
    5 / 6   double bump: two struts at offset times - pitch / roll (roll axis untested)
    b       VTOL airflow buffet sweep (0 -> 180 m/s in thick air)
    h       VTOL hover descent (ground-effect thrum, 40 m -> touchdown)
    l       full landing: VTOL deploy, gear down, hover descent, touchdown
    o / O   boost burst (spool up, hold, release) / boost until the tank runs dry
    k       space brake with boost (slowing hard: stick pushed forward)
    s       stop everything             ?  this list            q  quit
"""
import argparse
import sys
import time

import gear_ffb as gf
import moza_probe as mp

SHIP = "BENCH"
TICK_S = 0.06     # ~17 Hz, like the game stream
DENSITY = 1.2     # sea-level-ish air


class Bench:
    def __init__(self, feel, travel, boost_accel=50.0):
        self.feel = feel
        self.travel = travel
        self.boost_accel = boost_accel
        self.t0 = time.monotonic()
        feel.log = self.log
        for comp, seconds in travel.items():
            feel.learned[(SHIP, comp)] = seconds

    def log(self, msg):
        print(f"[{time.monotonic() - self.t0:7.2f}s] {msg}", flush=True)

    def run_for(self, seconds, each=None):
        """Tick the effects for a while, like frames arriving. each(now, fraction) runs per tick."""
        start = time.monotonic()
        while True:
            now = time.monotonic()
            frac = (now - start) / seconds if seconds else 1.0
            if frac >= 1.0:
                break
            if each:
                each(now, frac)
            self.feel.tick(now)
            time.sleep(TICK_S)

    # ---- building blocks (mirror what gear_ffb.run() does on real transitions) ----

    def start_travel(self, comp, deploying):
        state = "DEPLOYING" if deploying else "RETRACTING"
        self.log(f"{comp}: {'RETRACTED' if deploying else 'DEPLOYED'} -> {state}")
        self.feel.doors(comp)
        self.feel.travel_started(comp, time.monotonic(), SHIP, state=state)

    def finish_travel(self, comp, deploying):
        end = "DEPLOYED" if deploying else "RETRACTED"
        self.log(f"{comp}: -> {end}")
        self.feel.travel_ended(comp, time.monotonic(), completed=True)
        self.feel.lock(comp, end)
        self.feel.learned[(SHIP, comp)] = self.travel[comp]   # don't let bench timing drift the guess

    def cycle(self, comp, deploying):
        self.start_travel(comp, deploying)
        self.run_for(self.travel[comp])
        self.finish_travel(comp, deploying)
        self.run_for(0.4)

    def reversal(self, comp):
        self.start_travel(comp, True)
        self.run_for(self.travel[comp] * 0.45)
        self.log(f"{comp}: DEPLOYING -> RETRACTING (reversed)")
        self.feel.reverse(comp)
        self.feel.travel_started(comp, time.monotonic(), SHIP, reversal=True, state="RETRACTING")
        self.run_for(self.travel[comp] * 0.45)
        self.log(f"{comp}: -> RETRACTED")
        self.feel.travel_ended(comp, time.monotonic(), completed=True)
        self.feel.lock(comp, "RETRACTED")
        self.run_for(0.4)

    def touchdown(self, sink, double=None):
        self.log(f"touchdown at {sink} m/s" + (f", double bump ({double})" if double else ""))
        self.feel.touchdown(sink, double)
        self.run_for(1.2)

    def buffet_sweep(self):
        self.log("VTOL airflow buffet: 0 -> 180 m/s at sea-level density, 8 s")

        def each(now, frac):
            self.feel.buffet(now, "DEPLOYED", DENSITY, 180 * frac, radar_alt=500)
        self.run_for(8, each)
        self.feel.buffet(time.monotonic(), None, 0.0, 0.0)

    def hover_descent(self, seconds=6, land=True):
        self.log(f"VTOL hover descent: 40 m -> 1.5 m over {seconds} s at 4 m/s")

        def each(now, frac):
            self.feel.buffet(now, "DEPLOYED", DENSITY, 4.0, radar_alt=40 - 38.5 * frac)
        self.run_for(seconds, each)
        if land:
            self.feel.buffet(time.monotonic(), "DEPLOYED", DENSITY, 0.0, landed=True)

    def _boost_frame(self, now, output, reserves, accel, st):
        """One simulated frame: boost state plus a speed that changes by accel (m/s^2)."""
        dt = now - st["t"]
        st["t"] = now
        st["v"] = max(0.0, st["v"] + accel * dt)
        self.feel.boost(now, output, reserves)
        self.feel.surge(now, st["v"])

    def _settle(self, st, seconds=0.8):
        def each(now, frac):
            self._boost_frame(now, 0.0, st.get("res", 1.0), 0.0, st)
        self.run_for(seconds, each)

    def boost_burst(self):
        """Forward boost: output spools up ~0.5 s, holds 2 s, fades after release. Ship accelerates."""
        a = self.boost_accel
        self.log(f"boost burst: spool up 0.5 s, full 2 s, release 0.4 s; accelerating up to {a:.0f} m/s^2")
        st = {"t": time.monotonic(), "v": 100.0, "res": 1.0}

        def up(now, frac):
            st["res"] -= 0.005
            self._boost_frame(now, frac, st["res"], a * frac, st)

        def hold(now, frac):
            st["res"] -= 0.005
            self._boost_frame(now, 1.0, st["res"], a, st)

        def down(now, frac):
            self._boost_frame(now, 1.0 - frac, st["res"], a * (1 - frac), st)
        self.run_for(0.5, up)
        self.run_for(2.0, hold)
        self.run_for(0.4, down)
        self._settle(st)

    def boost_dry(self):
        """Full boost from 40% reserves until the tank runs dry: rough below 25%, then cuts dead."""
        a = self.boost_accel
        self.log(f"boost until empty: reserves 0.40 -> 0 over 4 s at full output, {a:.0f} m/s^2")
        st = {"t": time.monotonic(), "v": 100.0, "res": 0.4}

        def each(now, frac):
            out = min(1.0, frac * 4)
            st["res"] = max(0.0, 0.40 * (1 - frac))
            self._boost_frame(now, out, st["res"], a * out, st)
        self.run_for(4.0, each)

        def empty(now, frac):        # still holding boost, tank empty: no extra push any more
            self._boost_frame(now, 1.0, 0.0, 0.0, st)
        self.run_for(0.8, empty)
        self._settle(st)

    def space_brake(self):
        """Space brake with boost: boost burning while the ship slows hard -> stick pushed forward."""
        a = self.boost_accel
        self.log(f"space brake + boost: 300 m/s, slowing at {a:.0f} m/s^2 for 2.5 s")
        st = {"t": time.monotonic(), "v": 300.0, "res": 1.0}

        def up(now, frac):
            st["res"] -= 0.005
            self._boost_frame(now, frac, st["res"], -a * frac, st)

        def hold(now, frac):
            st["res"] -= 0.005
            self._boost_frame(now, 1.0, st["res"], -a, st)

        def down(now, frac):
            self._boost_frame(now, 1.0 - frac, st["res"], -a * (1 - frac), st)
        self.run_for(0.4, up)
        self.run_for(2.5, hold)
        self.run_for(0.4, down)
        self._settle(st)

    def full_landing(self):
        self.cycle("vtol", True)
        self.cycle("gear", True)
        self.hover_descent(land=False)
        self.feel.buffet(time.monotonic(), "DEPLOYED", DENSITY, 0.0, landed=True)
        self.touchdown(1.5)

    def compare(self):
        self.log("--- gear down ---")
        self.cycle("gear", True)
        self.run_for(1.5)
        self.log("--- VTOL deploy ---")
        self.cycle("vtol", True)

    def stop(self):
        self.feel.stop_all(time.monotonic())
        self.log("all stopped")


def read_key():
    try:
        import msvcrt
        return msvcrt.getwch()
    except ImportError:            # not Windows: line input
        return (input("> ").strip() or "?")[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dll", default=mp.DEFAULT_DLL)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every magnitude (0.1-1.5)")
    ap.add_argument("--dry-run", action="store_true", help="don't touch the MOZA, just print")
    ap.add_argument("--gear-s", type=float, default=4.3, help="gear travel time (Connie 4.3, 315p 3.3)")
    ap.add_argument("--vtol-s", type=float, default=1.6, help="VTOL travel time (Connie 1.6)")
    ap.add_argument("--double-ms", type=int, default=None, help="gap between the two strut hits (default 90)")
    ap.add_argument("--double-sink", type=float, default=1.5, help="sink rate for keys 5/6 (default 1.5)")
    ap.add_argument("--boost-max", type=int, default=None, help="boost rumble strength at full output (default 1400)")
    ap.add_argument("--boost-accel", type=float, default=50.0, help="simulated boost acceleration, m/s^2 (default 50)")
    ap.add_argument("--surge-per", type=float, default=None, help="acceleration load per m/s^2 (default 25)")
    ap.add_argument("--no-surge", action="store_true", help="boost without the acceleration load (compare)")
    ap.add_argument("--boost-roll", type=int, default=None,
                    help="EXPERIMENTAL boost sideways share as directionX (e.g. 3000 = sin 30deg = half)")
    ap.add_argument("--flip-touchdown", action="store_true",
                    help="reverse the touchdown direction for this run (compare forward vs back)")
    args = ap.parse_args()
    if not 0.1 <= args.scale <= 1.5:
        sys.exit("--scale must be 0.1-1.5")
    if args.flip_touchdown:
        gf.TOUCHDOWN["direction"] *= -1
    if args.boost_max is not None:
        if not 100 <= args.boost_max <= gf.VIBE_CAP:
            sys.exit(f"--boost-max must be 100-{gf.VIBE_CAP}")
        gf.BOOST["max"] = args.boost_max
    if args.surge_per is not None:
        if not 0 <= args.surge_per <= 100:
            sys.exit("--surge-per must be 0-100")
        gf.SURGE["per_ms2"] = args.surge_per
    if args.no_surge:
        gf.SURGE["per_ms2"] = 0
    if not 0 <= args.boost_accel <= 250:
        sys.exit("--boost-accel must be 0-250")
    if args.boost_roll is not None:
        if not 0 <= args.boost_roll <= 9000:
            sys.exit("--boost-roll must be 0-9000")
        gf.BOOST["roll_dir_x"] = args.boost_roll
    if args.double_ms is not None:
        if not 40 <= args.double_ms <= 300:
            sys.exit("--double-ms must be 40-300")
        gf.TOUCHDOWN["double"]["offset_ms"] = args.double_ms
    print(f"Touchdown direction: {'forward (away from hand)' if gf.TOUCHDOWN['direction'] > 0 else 'back (into the palm)'}")

    base = None
    try:
        if not args.dry_run:
            gf.warn_if_no_cockpit()
            input("Game not in a seat? Hand resting LIGHTLY on the stick? Enter to connect (Ctrl+C aborts)... ")
            mp.silence_native_console()
            base = gf.FlightBase(args.dll)
        feel = gf.Feel(base, args.scale, print)
        bench = Bench(feel, {"gear": args.gear_s, "vtol": args.vtol_s}, args.boost_accel)
        actions = {
            "g": lambda: bench.cycle("gear", True), "G": lambda: bench.cycle("gear", False),
            "v": lambda: bench.cycle("vtol", True), "V": lambda: bench.cycle("vtol", False),
            "r": lambda: bench.reversal("gear"), "R": lambda: bench.reversal("vtol"),
            "c": bench.compare,
            "1": lambda: bench.touchdown(0.5), "2": lambda: bench.touchdown(1.5),
            "3": lambda: bench.touchdown(3.0), "4": lambda: bench.touchdown(8.0),
            "5": lambda: bench.touchdown(args.double_sink, "pitch"),
            "6": lambda: bench.touchdown(args.double_sink, "roll"),
            "b": bench.buffet_sweep, "h": bench.hover_descent, "l": bench.full_landing,
            "o": bench.boost_burst, "O": bench.boost_dry, "k": bench.space_brake,
            "s": bench.stop,
        }
        menu = __doc__.split("Keys (case matters):")[1].rstrip()
        print("\nKeys:" + menu)
        while True:
            key = read_key()
            if key == "q":
                break
            if key == "?":
                print("\nKeys:" + menu)
                continue
            action = actions.get(key)
            if action is None:
                continue
            try:
                action()
            except KeyboardInterrupt:
                print("interrupted")
            bench.stop()
    except KeyboardInterrupt:
        print("stopped")
    except RuntimeError as e:
        print(f"Error: {e}")
    finally:
        if base:
            base.close()


if __name__ == "__main__":
    main()
