# Racing Telemetry Overlay

A Windows desktop overlay for **Assetto Corsa Competizione, F1 25, Automobilista 2, and Le Mans Ultimate**, built with Python and Qt.

See throttle, braking, steering, and available force feedback output while driving. Launch one app, open a supported game, and the overlay selects the telemetry source automatically.

![Demo showing throttle and brake traces, input bars, and the steering wheel](docs/images/overlay-preview.png)

*Demo preview. The graph displays throttle and brake only; FFB has a separate bar.*

[Quick start](#quick-start) · [Game setup](#game-setup) · [Controls](#controls) · [MOZA integration](#moza-pit-house-integration) · [Troubleshooting](#troubleshooting)

## Features

- Scrolling throttle and brake traces with adjustable history from 3–30 seconds.
- Live brake, throttle, and FFB bars, plus a rotating steering wheel and estimated angle.
- A slim red, blue, yellow, green, or checkered flag strip above the graph and input bars.
- Automatic game detection and switching through a single `start.vbs` launcher.
- Automatic visibility during live driving, with hiding outside sessions and after reported race finishes.
- Automatic session capture and a desktop performance report that opens after driving.
- Saved session history, lap comparison, and measured driving insights.
- A compact coaching line under the graphs, with optional offline Windows voice cues.
- Saved reference laps, distance-aligned live deltas, and workload-aware voice timing.
- Draggable, resizable, translucent window with saved position and appearance.
- Click-through locking, global shortcuts, and system tray controls.
- Automatic steering-range synchronization with MOZA Pit House.
- Optional CSV recording with game identification and the steering range used for each sample.
- Demo mode for previewing the overlay without a game or wheel.

## Supported games

| Game | Telemetry interface | FFB bar |
| --- | --- | --- |
| Assetto Corsa Competizione | Shared memory | Available |
| F1 25 | Local UDP, **2025 format** | N/A |
| Automobilista 2 | Project CARS 2 shared memory, **v14** | N/A |
| Le Mans Ultimate | Native `LMU_Data` shared memory | Available |

F1 25 and AMS2 do not expose a final FFB output signal through the interfaces used here. Their FFB bars show **N/A**, and their CSV FFB fields are empty. Steering shaft forces or lateral acceleration are not substituted for a clipping reading.

## Requirements

- **64-bit Windows.** Native game detection and shared-memory adapters require Windows.
- **64-bit Python 3.11 or newer.** The automatic launcher also requires the Windows Python launcher, `py`.
- A writable project folder for dependencies, preferences, logs, and recordings.
- Internet access when installing Python dependencies.
- **Borderless fullscreen or windowed mode** in the game.

MOZA hardware is optional. Other wheels can use a manually configured steering range. For automatic MOZA synchronization, keep Pit House running with the wheelbase connected.

Runtime dependencies are listed in [requirements.txt](requirements.txt): PySide6 Essentials, `atomics`, and `cbor2`.

## Quick start

1. Download the repository ZIP from GitHub and extract the complete folder, or clone the repository.
2. Install 64-bit Python with the `py` launcher. Check it in PowerShell with `py -3 --version`.
3. Configure your game's telemetry using [Game setup](#game-setup).
4. Double-click **`start.vbs`**. The first launch creates `.venv` and installs dependencies in the background; allow time for installation.
5. Open a supported game and enter a driving session. You can also start the overlay after the game is already running.
6. When the overlay appears, drag it into position. Right-click for settings, or press **Ctrl+Alt+L** to lock it and let mouse input pass through to the game. To position it before driving, double-click its tray icon for a temporary preview.

Use `start.vbs` for normal launches. It runs **`start.bat`** invisibly, so both files must stay in the project folder. Launching the batch file directly may briefly show a console. Startup errors are written to `launcher.log` beside the app.

To preview without a game, double-click **`demo.vbs`**. Demo mode is visibly labeled, uses simulated inputs, and stays in demo mode until you select a real source or restart normally.

### Automatic game selection

The app checks for supported game processes once per second:

- A supported game in the foreground takes priority.
- While the desktop or overlay menu has focus, the current game stays selected unless another supported game has opened.
- When the selected game closes, the overlay switches to another running supported game or displays **WAITING FOR GAME**.

Changing sources clears the old graph and finishes any active recording. The overlay's position and size stay the same.

**Game → Automatic** is the default. Manual source choices remain available in the right-click menu for troubleshooting. A normal restart returns to automatic detection.

### Automatic visibility

**Only show while driving** is enabled by default. The app starts in the system tray and shows the overlay when fresh live driving telemetry arrives. It hides when the game reports a pause, menu, replay, garage, or race finish, and when telemetry stops. Practice and qualifying driving sessions are included; visibility is not restricted to competitive races and does not depend on vehicle speed.

Race-end detection uses ACC's player race chequered flag, AMS2's race result state, F1's player lap result/session-end data, and LMU's player finish/session state. Visibility follows the state exposed by each game's interface; these signals are not a universal green-light countdown detector.

The app continues detecting games and reading telemetry while hidden, so it reappears automatically during the next live session. It preserves position, size, and click-through lock. Demo mode stays visible.

Red and checkered notices can keep the overlay visible for up to three seconds when live driving transitions to a stopped or finished session. It then hides normally. Repeated flag updates do not keep extending that notice.

For setup, double-click the tray icon or select **Show overlay (15s preview)**. The preview lasts 15 seconds and stays available while you drag or use the overlay menu. Disable **Only show while driving** in the menu to keep the overlay visible continuously. Both options are available from the system tray when the overlay is hidden.

### Launch from PowerShell

Use this route if Windows Script Host is unavailable, or to see startup errors directly. Run these commands from the extracted project folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Activating the virtual environment is not required. Optional commands:

```powershell
# Preview with simulated inputs.
.\.venv\Scripts\python.exe app.py --demo

# Override automatic detection for this session.
.\.venv\Scripts\python.exe app.py --game f125

# Available sources: auto, acc, f125, ams2, lmu.
.\.venv\Scripts\python.exe app.py --help
```

## Game setup

Automatic detection chooses the adapter. It does not enable telemetry inside the game. These instructions are also available through **Game telemetry setup…** in the overlay menu.

### Assetto Corsa Competizione

Start ACC in borderless fullscreen or windowed mode and enter a driving session. The overlay reads the game's existing shared memory; no telemetry plugin, UDP configuration, or broadcast password is required.

ACC and the original Assetto Corsa use the same shared-memory names. Run ACC without the original Assetto Corsa running alongside it to avoid ambiguous data.

### F1 25

Open **Settings → Telemetry Settings** and configure:

| Setting | Value |
| --- | --- |
| UDP Telemetry | **On** |
| UDP Broadcast Mode | **Off** |
| UDP IP Address | **127.0.0.1** |
| UDP Port | **20777**, or the matching custom port configured in the overlay |
| UDP Send Rate | **60 Hz** |
| UDP Format | **2025** |

The receiver reads the primary player's car using the packet's player index. It listens on the local PC only; remote and console telemetry are not supported by this configuration.

If another application already uses the port, choose a different **F1 UDP port…** in the overlay menu and enter the same value in F1. The default is 20777; saved custom ports take precedence.

For installations with the **2026 Season Pack**, select the **2025** UDP format explicitly. The 2026 packet layout is not supported. See [EA's F1 25 specification](https://forums.ea.com/t5/s/tghpe58374/attachments/tghpe58374/f1-games-game-info-hub-en/61/4/Data%20Output%20from%20F1%2025%20v3.pdf) for packet definitions and configuration details.

### Automobilista 2

1. Open **Options → System**.
2. Set **Shared Memory** to **Project CARS 2**.
3. Enter a driving session.

UDP is not required. The adapter supports the **v14** layout and uses its sequence counter to avoid reading while the game is updating data.

### Le Mans Ultimate

Use a game build exposing native **`LMU_Data`** shared memory, select borderless fullscreen or windowed mode, and enter a driving session.

A third-party rFactor 2 shared-memory plugin is **not required** for this adapter. Older builds without the native interface are unsupported.

The player vehicle index comes from the game. Telemetry is copied under the SDK's shared lock: the data mapping is read-only, while the separate synchronization page is updated to acquire and release the lock.

## Controls

| Action | Control |
| --- | --- |
| Move the overlay | Left-drag anywhere on the unlocked overlay |
| Open settings | Right-click the overlay or its system tray icon |
| Resize | **Ctrl + mouse wheel**, or the **Size** menu |
| Lock/unlock and toggle click-through | **Ctrl+Alt+L** |
| Start/stop CSV recording | **Ctrl+Alt+R** |
| Review sessions | Tray/right-click → **Performance report…** |
| Configure coaching and automatic reports | Tray/right-click → **Coaching & report settings…** |
| Quit | **Ctrl+Alt+Q** |
| Show and unlock a temporary setup preview | Double-click the tray icon, or choose **Show overlay (15s preview)** |

The overlay starts unlocked each time. While locked, use the global shortcut or tray icon to unlock it.

Position, size, background opacity, graph duration, steering inversion, fallback steering ranges, and the F1 port are saved automatically in `settings.json`. Position is saved after movement and immediately when you release a drag. If a saved position is entirely outside the connected screens, the overlay returns to the primary screen.

## Understanding the display

| Element | Meaning |
| --- | --- |
| Green trace | Throttle input, 0–100% |
| Red trace | Brake input, 0–100% |
| Left bar | Brake input |
| Middle bar | Throttle input |
| Right, amber bar | Absolute FFB output, where available |
| Steering wheel and angle | Estimated rotation based on normalized steering and the active rotation range |
| Thin strip at the top | Current supported race flag; black-and-white squares indicate the checkered flag |

The graph shows the most recent **8 seconds** by default. Change its duration in **Graph history**. FFB appears only as a bar, and clutch is omitted from both the display and new recordings.

### Race flags

The flag strip follows the selected game's telemetry and disappears when no supported flag is active or the data becomes stale. It adds no text labels or permanent empty bar. Red takes priority over checkered, blue, yellow, and green when multiple supported signals are present.

| Game | Flag source |
| --- | --- |
| ACC | Player flag plus global red, yellow, green, and chequered signals |
| F1 25 | Primary player's FIA status flags, red/checkered events, and player finish result |
| AMS2 | Highest flag colour in shared memory |
| LMU | Player blue/yellow/finish information and session phase; a stopped session supplies the red indication |

Availability and scope follow the game's interface: some signals are global, others apply to the player. A global checkered signal may arrive before the player's own finish. Source changes, replays, and disconnected telemetry clear the displayed flag. Demo mode cycles through all five flag styles and a clear state, changing every four seconds.

FFB is a game output signal, **not measured wheel torque in Nm**. A full bar indicates the signal reaching its normalized limit; it does not independently measure the physical wheelbase's torque or clipping behavior.

The steering calculation is:

```text
angle_degrees = steering_normalized × rotation_range_degrees / 2
```

For example, an input of `0.5` with a total range of `320°` displays `+80°`. Match the game's steering calibration to the wheel software for accurate estimates. Steering assists, input curves, and game-specific processing can affect how closely normalized telemetry follows physical wheel movement.

## MOZA Pit House integration

**Follow MOZA Pit House steering range** is enabled by default. With Pit House running and the wheelbase connected, the overlay reads the current maximum steering angle once per second while a game source is active.

When Pit House changes profiles—for example, from `540°` in ACC to `320°` in F1—the wheel animation and recorded steering angles follow. Manual range changes in Pit House are followed too.

Right-click to check the active value and source:

```text
Steering range: 540° (MOZA Pit House)
```

### Fallback and non-MOZA wheels

If Pit House does not reply for more than three seconds, the overlay uses a saved **game fallback**. Switching games discards the previous game's cached live range.

- Use **Fallback wheel rotation for this game…** to save an individual range for each game.
- Fresh installations use `320°` for F1 25 and `900°` for other games until customized. Existing installations retain their saved global range as the fallback for other games.
- Disable **Follow MOZA Pit House steering range** to use those ranges manually, including with other wheel brands.
- Demo mode uses the saved fallback and does not query Pit House.

The integration sends only local **read requests**. It does not change wheelbase settings, profiles, or FFB. It reads `MaximumAngle`, the steering input scale, rather than a potentially different `LimitAngle` soft stop. The control port is discovered from Pit House's `settings.ini` when available, with **40288** as the default.

The local protocol is documented by the [AZOM project](https://github.com/giantorth/AZOM/blob/main/docs/protocol/pithouse-udp/README.md). MOZA describes the total steering range in its [Pit House user manual](https://support.mozaracing.com/en/support/solutions/articles/70000625635-moza-pit-house-user-manual).

## Session reports and live coaching

Session capture, the live timing row, the coaching line, voice coaching, and automatic report opening are enabled by default. Launch **`start.vbs`** as usual; everything runs in the same tray app.

1. Start driving: the overlay appears, captures inputs, and provides brief coaching when a measured pattern warrants it.
2. Finish the race, return to the garage/session menu, or close the detected game: the overlay hides and the performance report opens on the overlay's monitor. Garage/menu transitions must remain stable for three seconds. Very short captures (under three seconds or ten samples) stay in history without opening a report automatically.
3. Review **Session analysis** for best lap, valid laps, consistency, input comparison, and insights. Choose throttle, brake, steering, or speed and hover over the graph to inspect values. Green shows the selected reference; blue shows your selected lap.
4. Open **History** to revisit saved sessions, or **Settings** to control recording, automatic opening, the coaching line, voice, volume, and cue frequency.
5. Start driving again: the report hides and the overlay returns. Closing the report also leaves the app running in the tray.

A pause stays within the current capture and does not open a report. A red-flag stoppage also preserves the capture. Reports use the existing automatic visibility controls; a temporary overlay preview or active menu can defer automatic opening until the overlay hides. **Performance report…** and **Coaching & report settings…** are always available from the tray/right-click menu.

![Desktop performance report with explicitly labeled synthetic demo data](docs/images/session-report.png)

*Synthetic demo report. Metrics in this image are examples; live reports are calculated from captured telemetry.*

### Timing and analysis

Automatic session capture samples fresh telemetry at up to **20 Hz**, independently of manual CSV recording. Lap clocks, counters, validity, track position, and available track/car names come from each game's telemetry interface. F1 identifies the formula category rather than an individual car model. Missing data is shown as unavailable.

Only complete, valid, timed laps count toward the best lap and consistency. Joining mid-lap, missing a substantial portion of a lap, or rewinding with a flashback can leave partial captures; their inputs remain reviewable. The final unfinished lap is also partial. The app uses the game's reported last-lap time rather than inventing a time from the desktop clock. Consistency requires at least three eligible laps and is calculated as `100 × (1 − standard deviation / mean lap time)`.

Comparisons align by lap distance when available, otherwise by the supplied lap clock or captured time. Braking insights compare matched brake-onset positions; they describe a difference without claiming it caused a lap-time loss. Pedal overlap and FFB saturation summaries describe the captured signals, not wheelbase torque or an ideal racing line.

### Voice coaching

The coach checks sustained pedal overlap, sustained FFB saturation where available, repeated abrupt brake releases while steering, prolonged coasting, and new valid reference/best laps. It waits for initial data, keeps each message brief, and limits spoken messages to one every **20 seconds** by default, with a longer cooldown for repeated warnings. Visual cues can appear immediately; speech waits for suitable driving conditions. Pause/garage transitions clear queued speech.

Before speaking, the scheduler requires one second of stable, low-steering, low-braking driving at speed. It considers steering changes, pedal changes, and acceleration estimated from speed samples. A validated reference supplies upcoming braking/steering activity. The available window shrinks at higher current speed and includes a conservative reduction plus a margin around the estimated speech duration. Game track length is used where available; otherwise the estimate uses reference timing and reference/current speed. This is a conservative forecast, not a guarantee of road or traffic conditions.

Messages are prioritized, kept in a bounded queue with one item per category, and expire after about twenty seconds. Braking, steering corrections, caution flags, missing position/reference data, and shortened communication windows can interrupt speech. With no trustworthy reference, automatic voice remains silent while visual coaching and recording continue. The status beside the coaching line explains whether voice is muted, speaking, or waiting for data or a longer window. **Test voice** intentionally bypasses driving restrictions.

Nearby opponents, overtaking, grip, tyre condition, and actual driver stress are not modeled. Complete live driving validation is still required; workload and communication windows are input-based heuristics.

Voice uses the installed Windows SAPI voice through a hidden PowerShell helper. No API key, account, cloud service, microphone, or extra Python package is required. Use **Settings → Test voice** to check your Windows audio output. Demo mode shows coaching without automatically speaking. Coaching is based on input patterns, not a trained circuit-specific driving model.

### Reference laps and live delta

Complete a clean lap with continuous lap-clock and track-position data to establish a reference. References stay in local session history and are selected automatically on later launches. **Settings → Reference lap**, or the selector in **Session analysis**, chooses:

| Mode | Reference |
| --- | --- |
| Personal best (default) | Fastest eligible distance reference across saved sessions with the same simulator, track/layout, car identifier, and demo/live status |
| Session best | Fastest eligible reference within the current or selected session |
| Previous valid lap | Most recent eligible completed lap in the session; report comparisons use a lap preceding the selected lap |

References require valid, complete laps, sufficient samples, coverage near both ends of the circuit, monotonic distance/time, and no substantial gaps. An incomplete faster capture cannot replace a trustworthy slower reference. Materially different reported circuit lengths are kept separate. Demo references never mix with real driving. Stored captures from before this feature can qualify if they contain the required data.

F1 currently identifies the formula category rather than an individual car model. Until a more specific identifier is available, **Personal best falls back to Session best for F1**, and the interface labels that fallback. References do not currently distinguish weather, fuel, tyres, setup, or balance-of-performance changes.

The compact timing row shows lap number, current clock, last lap, and delta. The delta interpolates the reference clock at the same normalized track position: **negative/green means ahead; positive/red means behind**. It is an estimate based on sampled telemetry. Missing metadata, invalid laps, substantial data gaps, and flashbacks suppress the delta instead of fabricating a value. A rewound/interrupted lap remains suppressed until the next lap; a normal pause preserves the comparison. Change reference mode only when you intend to change the baseline.

The timing row and coaching line have independent visibility toggles in Settings. Existing overlay controls and graph layout remain available.

### Local history and privacy

Session inputs and reports are saved locally in **`sessions/telemetry.sqlite3`**. Voice-helper errors are logged in **`sessions/voice.log`**. No telemetry is uploaded. Session history grows as you drive; there is no automatic deletion policy. To clear it, quit the app and remove the `sessions/` folder. This does not delete manual CSV files or your overlay preferences. Both `sessions/` and personal `settings.json` are excluded from Git.

If the session folder cannot be written, the app keeps a temporary in-memory history and displays the limitation in report Settings. Keep the application folder writable for persistent reports. A single-instance lock prevents a second launcher from opening another capture process.

## CSV recording

Press **Ctrl+Alt+R** or select **Record CSV** to start or stop recording. Files are saved under `recordings/`, with a timestamped filename prefixed by game: `acc_`, `f125_`, `ams2_`, or `lmu_`.

| Column | Description |
| --- | --- |
| `utc` | UTC timestamp in ISO 8601 format |
| `elapsed_s` | Seconds since recording started, using a monotonic clock |
| `packet_id` | Adapter sample/frame identifier; semantics differ between games |
| `source` | `LIVE` or `DEMO` |
| `game` | `acc`, `f125`, `ams2`, or `lmu` |
| `throttle` | Normalized throttle, 0–1 |
| `brake` | Normalized brake, 0–1 |
| `ffb_signed` | Signed normalized FFB, −1 to 1; empty when unavailable |
| `steering_normalized` | Steering input, −1 to 1, with configured inversion applied |
| `steering_degrees_estimated` | Estimated wheel angle using the active range |
| `rotation_setting_degrees` | Total rotation range used for that row, including live MOZA updates |
| `speed_kmh` | Vehicle speed in km/h |

Recording samples new telemetry at approximately **60 Hz**. It is not a lossless capture of every game physics update. Paused, replay, or spectating intervals are suppressed where state information is available. F1 also filters duplicate frames and frozen session timestamps, but its flags do not identify every offline replay situation.

Disconnected intervals produce no rows. Recording can resume when telemetry returns for the same selected source. **Switching games or closing the detected game finishes the recording**; start a new recording for the next game.

Files are flushed approximately once per second and closed on normal exit. Demo files use a `demo_` prefix and a `DEMO` source value. These files contain telemetry data, not video.

## Streaming and capture

For OBS or similar software, use Display Capture or test Window Capture for the game's **Telemetry Overlay** window. Enable transparency if the capture method offers it. Game Capture alone may omit an external desktop overlay.

The window title changes with the selected game, so you may need to reselect it in a capture source after switching games. Make a short test recording to confirm visibility and transparency with your setup.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| No overlay before driving | Expected with **Only show while driving** enabled. Check the tray icon and double-click it for a temporary preview. |
| No tray icon or startup fails | Read `launcher.log`. Check `py -3 --version`, internet access for dependency installation, and folder write permissions. Use the PowerShell launch instructions to see errors directly. |
| Windows Script Host is unavailable | Launch with Python using the [PowerShell instructions](#launch-from-powershell). |
| **WAITING FOR GAME** | Start a supported game and allow a second for detection. Manual **Game** selection can help isolate detection issues. |
| **WAITING FOR SESSION** or no moving inputs | Enter a driving session and check the telemetry setup above. Menu screens may not provide live physics data. |
| **SET F1 UDP FORMAT TO 2025** | Select **2025** in F1's UDP Format setting. |
| F1 reports an unavailable UDP port | Close another receiver using that port, or choose an unused port in both F1 and the overlay. Run one overlay instance. |
| AMS2 reports an unsupported memory version | Confirm Project CARS 2 shared memory is enabled. A changed SDK layout may require an adapter update. |
| LMU never connects | Confirm the game build exposes native `LMU_Data` shared memory. The adapter does not read the legacy plugin's mappings. |
| Overlay disappears behind the game | Use borderless fullscreen or windowed mode. True exclusive fullscreen is unsupported by this desktop overlay. |
| Overlay cannot be dragged | Press **Ctrl+Alt+L** to unlock it, or double-click its tray icon. |
| Shortcut does not work | Check the overlay for a hotkey conflict. Use tray controls and run the game and overlay at the same privilege level. |
| Steering angle looks wrong | Check the range and its source in the right-click menu. Keep Pit House running, or set the correct per-game fallback. Match the game's calibration and check steering inversion. |
| MOZA range shows **game fallback** | Confirm Pit House and the wheelbase are connected. The local read interface must be available; software versions may differ. |
| FFB shows **N/A** | Expected for F1 25 and AMS2 with these telemetry interfaces. |
| No spoken coaching | Use report **Settings → Test voice**, check volume and Windows audio output, and complete a clean distance reference. Automatic speech requires a qualifying cue, stable driving, enough room before reference braking/steering, and an elapsed cooldown. The overlay displays the waiting status. Check `sessions/voice.log` for voice-helper errors. |
| Live delta shows **—** | Check automatic capture is enabled and a valid reference exists for the selected mode. Invalid, rewound, interrupted, or position-less laps suppress the delta. |
| Report shows unavailable timing or partial laps | Complete clean laps with uninterrupted telemetry. Missing game fields, joining mid-lap, and flashbacks can limit analysis; input traces remain available. |
| Preferences need resetting | Close the overlay and delete `settings.json`. Defaults are used on the next launch. |

### Compatibility and validation

The app is Windows-only and uses game-specific binary layouts. Game updates can require adapter changes. True exclusive fullscreen and VR compositor overlays are not supported.

ACC has been exercised in a driving session, and a live MOZA steering-range read has been verified. F1 25, AMS2, and LMU adapters have protocol, simulated-data, and native synchronization coverage; complete driving-session validation for those adapters remains outstanding. The development environment uses 64-bit Python 3.14; other supported Python versions have not all been exercised.

When reporting a problem, include the game/version, Python version, displayed status, reproduction steps, and relevant error text. For F1, include the UDP format and port; for steering issues, include the range source and Pit House version.

## Development

### Repository layout

```text
app.py              Qt interface and application lifecycle
autodetect.py       Windows process detection and source selection
games.py            F1 25, AMS2, and LMU adapters
telemetry.py        Common sample model, ACC reader, and demo source
steering.py         MOZA range synchronization and fallback selection
raceflags.py        Flag normalization and brief session-transition notices
analysis.py         Session capture, SQLite history, and measured lap analysis
reports.py          Desktop report, history, settings, and interactive lap graphs
coaching.py         Rate-limited input-pattern coaching
references.py       Validated saved references, live deltas, and window estimates
engineer.py         Driving workload heuristics and queued speech scheduling
speech.py           Hidden offline Windows SAPI voice helper
storage.py          Preferences and CSV recording
windows.py          Native hotkeys, click-through, and window ordering
start.vbs           Console-free launcher
start.bat           Environment setup and application startup
demo.vbs            Console-free demo launcher
requirements.txt    Runtime dependencies
docs/images/        README preview image
tests/              Automated checks; not required to run the overlay
tools/              SDK layout inspection utility; development only
```

`settings.json`, `.venv/`, `recordings/`, `sessions/`, `.overlay.lock`, `artifacts/`, `launcher.log`, and Python caches are generated locally and excluded by `.gitignore`. Keep personal preferences, session history, and recordings out of the repository. README previews are stored separately in `docs/images/` so they are included on GitHub.

### Run checks

After installing dependencies:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
```

The default GUI tests use Qt's offscreen platform. Native window-ordering, click-through, and hotkey tests run separately in an interactive Windows desktop session:

```powershell
$env:QT_QPA_PLATFORM = 'windows'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_windows.py -v
Remove-Item Env:QT_QPA_PLATFORM
```

Coverage includes binary decoding, malformed input handling, source switching, saved preferences, CSV output, local UDP exchange, port conflicts, native LMU lock synchronization, MOZA range changes and expiry, lap validity/partial captures, flashbacks, garage/report transitions, saved history, coaching cooldowns, reference isolation and persistence, delta interpolation and suppression, queued lap boundaries, communication-window predictions, workload gating, speech interruption, and hidden voice-helper commands. Speech checks render into memory without playing sound and require access to installed Windows voices. Tests use synthetic telemetry and do not require a game or wheelbase.

Regenerate the labeled demo screenshots with `python -m tools.preview_report`. This uses temporary preferences and history and does not change your saved overlay position.

### Inspect SDK layouts

[tools/inspect_sdk.py](tools/inspect_sdk.py) reads local game headers and prints structure sizes and offsets. It is a development check for detecting SDK changes, not a runtime dependency:

```text
python tools/inspect_sdk.py <AMS2-SharedMemory.h> <LMU-SDK-directory>
```

The relevant files ship with the games:

- AMS2: `Support/SharedMemory/AMS2_SharedMemoryExampleApp/SharedMemory.h`.
- LMU: `Support/SharedMemoryInterface/SharedMemoryInterface.hpp` and `InternalsPlugin.hpp`.

The proprietary SDK headers are not bundled with this repository. The utility reports offsets; it does not automatically update adapters.

## References

- [ACC shared-memory documentation](https://github.com/rrennoir/PyAccSharedMemory/blob/main/ACCSharedMemoryDocumentationV1.8.12.pdf) and [reader field descriptions](https://github.com/rrennoir/PyAccSharedMemory).
- [EA F1 25 UDP specification](https://forums.ea.com/t5/s/tghpe58374/attachments/tghpe58374/f1-games-game-info-hub-en/61/4/Data%20Output%20from%20F1%2025%20v3.pdf).
- [MOZA Pit House user manual](https://support.mozaracing.com/en/support/solutions/articles/70000625635-moza-pit-house-user-manual).
- [AZOM Pit House UDP protocol documentation](https://github.com/giantorth/AZOM/blob/main/docs/protocol/pithouse-udp/README.md).
- [Microsoft's explanation of fullscreen presentation and overlays](https://devblogs.microsoft.com/directx/demystifying-full-screen-optimizations/).
- [Microsoft SAPI speech flags](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ee125223(v=vs.85)).
