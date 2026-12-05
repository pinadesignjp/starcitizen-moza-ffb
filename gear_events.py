"""Gear transition detector for Star Citizen's local telemetry stream.

Prints BUMP / THUMP when the landing gear (or VTOL) changes state, with
timestamps and how long each movement took. No hardware yet: this is the
logic that will later drive the MOZA AB6.

Also used by gear_ffb.py as a library. Needs the telemetry stubs (setup.ps1):
    py gear_events.py
Stop with Ctrl+C.
"""
import argparse
import time

import telemetry_proto as tp

PREFIX = "VEHICLE_COMPONENT_DEPLOYMENT_STATE_"

# (old, new) -> effect. Anything not listed (including None -> X) is silent.
EFFECTS = {
    ("RETRACTED", "DEPLOYING"): "BUMP",     # uplocks release
    ("DEPLOYED", "RETRACTING"): "BUMP",
    ("DEPLOYING", "RETRACTING"): "BUMP",    # reversed mid-travel
    ("RETRACTING", "DEPLOYING"): "BUMP",
    ("DEPLOYING", "DEPLOYED"): "THUMP",     # locked down
    ("RETRACTING", "RETRACTED"): "THUMP",   # locked up
}
MOVING = {"DEPLOYING", "RETRACTING"}
STALE_AFTER_S = 2.0  # no frames for this long -> forget state


def short(state_value):
    return tp.pb.VehicleComponentDeploymentState.Name(state_value).removeprefix(PREFIX)


def read_component(frame, name):
    """Return 'DEPLOYED' etc., or None when there is no vehicle / no such component."""
    if not frame.HasField("vehicle"):
        return None
    state = frame.vehicle.state
    if not state.HasField("flight"):
        return None
    flight_state = state.flight.state
    if not flight_state.HasField(name):
        return None
    return short(getattr(flight_state, name))


class Tracker:
    """Watches one component (gear or vtol) and reports transitions."""

    def __init__(self, label):
        self.label = label
        self.prev = None
        self.moving_since = None

    def update(self, current, now):
        """Return a list of output lines for this frame (usually empty)."""
        out = []
        if current == self.prev:
            return out
        effect = EFFECTS.get((self.prev, current)) if self.prev and current else None
        note = ""
        if current in MOVING:
            self.moving_since = now
        elif effect == "THUMP" and self.moving_since is not None:
            note = f"  (travel {now - self.moving_since:.2f} s)"
            self.moving_since = None
        if effect:
            out.append(f"{effect:5}  {self.label}: {self.prev} -> {current}{note}")
        else:
            out.append(f"       {self.label}: {self.prev} -> {current}  (no effect)")
        self.prev = current
        return out

    def reset(self):
        self.prev = None
        self.moving_since = None


def stamp(now, start):
    return f"[{now - start:8.2f}s]"


def run(address):
    tp.require()
    channel = tp.grpc.insecure_channel(address)
    stub = tp.pb_grpc.GameTelemetryServiceStub(channel)
    trackers = [Tracker("gear"), Tracker("vtol")]
    start = time.monotonic()
    last_frame = None
    frames = 0
    print(f"Connecting to {address} ... (Ctrl+C to stop)")
    for frame in stub.TelemetryStream(tp.pb.TelemetryStreamRequest()):
        now = time.monotonic()
        frames += 1
        if frames == 1:
            print(f"{stamp(now, start)} first frame received")
        if last_frame is not None and now - last_frame > STALE_AFTER_S:
            print(f"{stamp(now, start)} stream was silent {now - last_frame:.1f} s, state reset")
            for t in trackers:
                t.reset()
        last_frame = now

        for event in frame.events.events:
            name = tp.pb.GameEvent.GameEventType.Name(event.type).removeprefix("GAME_EVENT_TYPE_")
            print(f"{stamp(now, start)} event  {name}")

        for t in trackers:
            for line in t.update(read_component(frame, t.label), now):
                print(f"{stamp(now, start)} {line}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--address", default="127.0.0.1:2942")
    args = parser.parse_args()
    try:
        run(args.address)
    except KeyboardInterrupt:
        print("stopped")
    except tp.RpcError as e:
        print(f"gRPC error: {e.code().name}: {e.details()}")
    except RuntimeError as e:
        print(e)


if __name__ == "__main__":
    main()
