"""Loads the generated Star Citizen telemetry stubs (sc_telemetry_v1_pb2*.py) if they exist.

They are NOT part of this repo: setup.ps1 downloads the schema (.proto) from SpartanWolf723's
sc-telemetry-api repo and generates them. Everything that doesn't talk to the game - the bench
(ffb_bench.py) and the MOZA tools - works without them.
"""
try:
    import grpc
    import sc_telemetry_v1_pb2 as pb
    import sc_telemetry_v1_pb2_grpc as pb_grpc
    ERROR = None
    RpcError = grpc.RpcError
except ImportError as e:          # stubs not generated yet, or grpcio not installed
    grpc = pb = pb_grpc = None
    ERROR = e

    class RpcError(Exception):    # placeholder so `except RpcError` still works
        pass


def require():
    """Call before talking to the game. Raises RuntimeError with setup instructions if stubs are missing."""
    if ERROR is not None:
        raise RuntimeError(
            "Telemetry schema not set up yet (" + str(ERROR) + ").\n"
            "Run setup.ps1 in this folder - it downloads sc_telemetry_v1.proto and generates the\n"
            "Python stubs. See README.md, 'Install'. (The bench, ffb_bench.py, works without it.)")
