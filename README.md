# starcitizen-moza-ffb

Force feedback for the **MOZA AB6** flight base, driven by **Star Citizen's local telemetry**.
Feel your landing gear lock, your touchdowns, VTOL transitions, airflow buffet and boost -
without any in-game force-feedback support. 

Developed with AI coding assistance; every effect is tested by hand on real hardware.

> **Status:** early and experimental. Built and tested on one AB6 with Star Citizen **LIVE 4.10**
> (Constellation, 315p, Hornet F7A). Other MOZA bases (AB9) will probably work but are untested.
> Not affiliated with or endorsed by Cloud Imperium Games or MOZA.

## What you feel

| In game | On the stick |
|---|---|
| Landing gear starts moving | gear doors open then a vibration that builds over the travel |
| Gear locks down / up | a solid thump |
| VTOL transition | a smooth swing that swells and eases off, plus a low groan - different from gear on purpose |
| Touchdown | impact scaled to your sink rate, a rebound; hard landings add a bottom-out hit and a shudder |
| VTOL hover close to the ground | engine/duct thrum that grows as you get lower (ground effect) |
| VTOL mode at speed in atmosphere | buffet that grows with dynamic pressure (air density x speed²) |
| Boost | engine rumble that follows boost output, gets rough when reserves run low, stops when empty |
| Boost acceleration | stick pulled back while you speed up, pushed forward while you brake |

Travel times are learned per ship, so the gear build-up peaks right at the lock.
Everything is driven by real telemetry values - nothing is guessed from sound or screen.

---

## What you need

- **Windows 10 or 11**
- **MOZA AB6 flight base** and **MOZA Cockpit** (MOZA's software) - [download](https://support.mozaracing.com/en/support/solutions/articles/70000666515-moza-cockpit-download)
- **MOZA Flight SDK** (free) - [mozaracing.com/pages/sdk](https://mozaracing.com/pages/sdk). Tested with 1.0.0.6.
- **Python 3.10 or newer** - [python.org](https://www.python.org/downloads/) (tested with 3.12)
- **Star Citizen LIVE 4.10** (see [Star Citizen 5.0 / PTU](#star-citizen-50--ptu) below)

## Install

**1. Python.** Install it from python.org. On the first installer screen, tick **"Add python.exe to PATH"**.

**2. MOZA Cockpit.** Install it, connect the base, make sure Cockpit sees it.

**3. MOZA Flight SDK.** Download the ZIP from [MOZA's SDK page](https://mozaracing.com/pages/sdk) and unzip it
anywhere (e.g. `C:\MOZA_SDK`). You'll need the path to `MOZA_SDK.dll`, which is inside
`...\MOZA_SDK\x64-release\bin\`.

**4. This repo.** Green **Code** button → **Download ZIP**, unzip it - or `git clone` it.

**5. Run the setup** in the repo folder (right-click the folder → *Open in Terminal*, or open PowerShell there):

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

It checks Python, installs the packages, downloads the telemetry schema, asks where `MOZA_SDK.dll` is,
and offers to switch on Star Citizen's telemetry. You can run it again any time; it only redoes what's missing.

**6. Restart the RSI Launcher completely** (tray icon → Quit, then start it again) so the game picks up the
telemetry setting. Then **open a new terminal window** - new settings only reach new windows.

<details>
<summary>What setup.ps1 does, if you'd rather do it by hand</summary>

```powershell
py -m pip install -r requirements.txt
# telemetry schema - from SpartanWolf723's repo (it isn't redistributed here):
Invoke-WebRequest https://raw.githubusercontent.com/SpartanWolf723/sc-telemetry-api/main/sc_telemetry_v1.proto -OutFile sc_telemetry_v1.proto -UseBasicParsing
py -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. sc_telemetry_v1.proto
# where the MOZA SDK is:
setx MOZA_SDK_DLL "C:\MOZA_SDK\x64-release\bin\MOZA_SDK.dll"
# Star Citizen LIVE 4.10 serves telemetry only with this user variable:
setx GRPC_CLIENT_SERVER_ENABLED true
```
</details>

## Try it without the game first

**MOZA Cockpit must be running.** Without it the base accepts every command and does nothing - no error,
just no force. The scripts warn you if they can't find Cockpit.

Don't sit in a ship in-game, rest your hand **lightly** on the stick, and start at half strength:

```powershell
py ffb_bench.py --scale 0.5
```

Then press keys to play effects (case matters):

| Key | Effect | Key | Effect |
|---|---|---|---|
| `g` / `G` | gear down / up | `v` / `V` | VTOL deploy / retract |
| `r` / `R` | gear / VTOL reversed mid-travel | `c` | gear, then VTOL - compare them |
| `1`–`4` | touchdown: feather / normal / firm / slammed | `5` / `6` | double bump: nose-then-mains / one side-then-other |
| `b` | VTOL airflow buffet sweep | `h` | VTOL hover descent to touchdown |
| `l` | full landing sequence | `o` / `O` | boost burst / boost until empty |
| `k` | space brake with boost | `s` / `?` / `q` | stop / help / quit |

The bench uses exactly the same code and settings as the in-game script, so what you feel here is what
you get in game. If something's too strong, see [Tuning](#tuning).

## In game

1. Start **MOZA Cockpit**.
2. Start Star Citizen (LIVE) and get into a ship's pilot seat.
3. In the repo folder: `py gear_ffb.py`

You'll see a line for each effect as it fires. Stop with **Ctrl+C** - it releases the base cleanly.
Useful options: `--scale 0.7` (everything 30% weaker), `--dry-run` (no MOZA at all, just prints what it would do).

## Safety

This software drives motors attached to your hand. It's built to be careful, but please:

- **Start at `--scale 0.5`** on the bench and work up.
- Every force has a hard ceiling in the code (`PULSE_CAP`, `VIBE_CAP`, `HOLD_CAP`, `SURGE_CAP` in `gear_ffb.py`).
  Don't raise them without testing on the bench first.
- Vibrations and held forces end by themselves if the script dies (they're sent with short lifetimes).
- MOZA Cockpit's overall strength setting still applies on top of everything here.
- If you change force code - or run someone else's changes - test on the bench before flying.

## Tuning

All the feel lives in tables at the top of `gear_ffb.py` (`DOORS`, `STRUT`, `LOCK`, `TOUCHDOWN`, `VTOL_SWING`,
`BUFFET`, `HOVER`, `BOOST`, `SURGE`). Edit, restart the bench, press the key again.
Many things can be tried without editing - see [docs/TUNING.md](docs/TUNING.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Commands run, no errors, but **no force at all** | MOZA Cockpit isn't running. Start it. |
| `Where is MOZA_SDK.dll?` | Run `setup.ps1` again (or `setx MOZA_SDK_DLL "...\MOZA_SDK.dll"`), then open a **new** terminal. |
| `Telemetry schema not set up yet` | Run `setup.ps1`. |
| `gRPC error: UNAVAILABLE` | Game not running, not spawned in yet, or telemetry not enabled: check `GRPC_CLIENT_SERVER_ENABLED=true` and that you fully restarted the RSI Launcher. |
| `Moza_Initialize failed` / `Flight base not found` | Is the base powered and visible in MOZA Cockpit? `py moza_probe.py` shows what the SDK sees. |
| Chinese text flooding the console | That's MOZA's DLL logging. It's hidden by default; `--sdk-log` shows a partial English translation. |
| `setup.ps1 cannot be loaded ... running scripts is disabled` | Use the full command: `powershell -ExecutionPolicy Bypass -File .\setup.ps1` |
| Effects stop mid-flight | The game stream paused (loading, menu). It recovers on the next frames; restart the script if not. |

## Star Citizen 5.0 / PTU

Telemetry is switched on differently in 5.0 (`server.game.telemetry.enabled = 1` in `USER.cfg`), and 5.0 adds a
dedicated force-feedback stream. Recent PTU builds tested so far didn't serve telemetry at all. This project
targets LIVE 4.10 until 5.0 behaves; expect changes when it does.

## Files

| File | What it is |
|---|---|
| `gear_ffb.py` | the in-game script (all effects and their tuning tables) |
| `ffb_bench.py` | play every effect without the game |
| `gear_events.py` | gear/VTOL transition detection (used by `gear_ffb.py`; also runs on its own as a text-only monitor) |
| `telemetry_proto.py` | loads the generated telemetry stubs, with a helpful message if they're missing |
| `moza_probe.py` | MOZA SDK bindings (used by everything); run it to see what the SDK sees |
| `moza_bump.py` | MOZA command helpers (used by everything); run it for a single test pulse |
| `moza_axis_probe.py`, `moza_dump.py` | developer tools: force-direction tests, full device command/parameter dump |
| `setup.ps1` | one-time setup |
| `docs/MOZA_SDK_NOTES.md` | what we learned about the MOZA SDK that its docs don't say |
| `docs/TUNING.md` | adjusting the feel |

## Contributing

Issues and ideas are welcome. For anything bigger than a small fix, please open an issue first so we can talk
it through. Pull requests that touch force output must be tested on real hardware at low `--scale`, and will be
read carefully before merging - it's hardware attached to people's hands.

## Credits

- **SpartanWolf723** - [sc-telemetry-api](https://github.com/SpartanWolf723/sc-telemetry-api): the telemetry
  schema and field reference this project is built on. Via that project, credit also to **Mallachi**'s Star
  Citizen telemetry skill for Wingman AI and **ShipBit**'s Wingman AI for the original field mapping.
- **MOZA** for publishing a usable SDK.

## License

MIT - see [LICENSE](LICENSE). The telemetry schema (fetched from SpartanWolf723's repo) and the MOZA SDK are not
part of this repo and keep their own terms.
