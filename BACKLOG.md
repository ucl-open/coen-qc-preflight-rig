# Backlog

History is in `git log`.

## Open

- The arena preflight (`src\arena.bonsai`) needs a lib-coen-rigs release with `ArenaHardware`, `LitRegion` and `LitLabels` (branch `arena-rig`, to be 2.2.0). Merged on the 2.1.1 pin, every workflow breaks, not only the arena's: `src\TaskLogic\Preflight.cs` (`CheckTiles`) builds into the one `Extensions.dll` that `src\dome.bonsai` and `src\bbox.bonsai` load too, and it does not compile without those types. Nor can main take the 2.2.0 pin without this branch: 2.2.0 adds `ledArena` to `PREFLIGHT_DEVICE_KINDS`, and main's `plan.py` has no `_FIELDS` entry for it, so `plan` raises KeyError on every rig.yml, a dome's and a box's included. The pin and this branch go in together. Then run it on PINK-ACUTE: it has never run on hardware, and the arena's `rig.yml` is not on the share yet (the test fixture's ports and serials are invented).
- Run the bbox preflight on a rig: it has not run on one since the rig lists (16 Nov 2026). The dome preflight has not run headless (a dome run opens the projector full screen).
- A dome stop can be held in BonVision's teardown (`ReplaySubject<OpenTK.Matrix4>` Unsubscribe under the draw chain, GREEN-DOME-2, 15 Nov 2026); `EndAfterStop` ends Bonsai 2 s after the stop meanwhile. Wants full stacks of a held stop (`GraceSeconds` 0 in a scratch copy).
- Thresholds set on a rig.
- The LED arena's tiles on PINK-ACUTE: `ledArena`'s `minLitPixels` (50), `minSeparationPixels` (10) and `maxPlaceErrorCm` (5, half the 10 cm tile pitch) in `config\thresholds.yml` are guesses until an arena exists; set them from the first run's `tiles` in `last.json` (each tile's `pixelsAbove`, centroid and `placeErrorCm`; a lens's distortion shows as place errors growing to the edges), check `tileMapping.settleFrames` gives the LEDs time to change (no tile's light in the next off row), and unplug one tile to see it named.
- The speaker check on a dome (nobody on Remote Desktop): read `offsetMs` and each `aboveFloorDb` in `last.json`, then set `maxLatencyMs` and `minAboveFloorDb` from them; unplug one speaker to see it named.
- The projector timing on a dome (Pip's go, nobody on Remote Desktop), after lib-coen-rigs PR #65 is released into this repo: read each line of the Projector's `timing` in `last.json` on a 1-pulse dome (BLUE-OPTO-2) and a 3-pulse one, then set `minMatch`, `minWindowMatch` and `maxRenderToLightMs`; check the photodiode sees the square on GREEN-DOME-2 (it never has). If a real projector does not read back a bit a frame (sporadic mismatches at every delay), give ProjectorCode a setting that holds each bit for 2 frames (the judge reads the colours from the rows, so it needs no change).

## Decided

- The Zapit camera is rig.yml's `camera: zapit:` entry (`discriminatorType: PylonCamera`, named by `zapit.camera: Camera-Zapit`), so `PreflightChecks` lists it as `Camera-Zapit` like any camera; lib's `ZapitCameraView` opens it alone and taps it, and `src\dome.bonsai` has no tap of its own (4 Dec 2026). A camera a CameraTrigger line names is held to `minRateFraction` of its trigger; a `PylonCamera` no line names runs free and is held to `freeRunningRateFraction` (0.90) of its `pfsPath`'s AcquisitionFrameRate (lib's `.pfs` reader, the path against rig.yml's folder), and fails when the `.pfs` gives none. It counts toward the pass like any camera row.
- One workflow per rig kind on its rig list, no device opened by hand (Pip, 16 Nov 2026): `src\dome.bonsai` (`DomeHardware`, `config\task-dome.yml`) and `src\bbox.bonsai` (`BBoxHardware`, `config\task-bbox.yml`); `src\arena.bonsai` (`ArenaHardware`, `config\task-arena.yml`) for the open LED arena, whose LED arena is no counted device: its tiles are the `LedArenaTiles` part's, lit one by one for the overhead camera (16 Dec 2026).
- Pulse and Reset are lib's `ManualPulses`; the spouts move by the lick spout stage's own commands.
- Speakers: heard by the microphone, no person asked (Pip, 13 Dec 2026; it replaced evidence plus person, 15 Nov 2026): one burst per speaker in its own 300 ms slot from Go, the recording judged in Python, every speaker heard to pass and each silent one named.
- Projector: no person asked (Pip, 13 Dec 2026): the photodiode seeing the sync square shows the picture reaches the screen, so the projector passes on its frame count and its four timing lines. The white field stays under the square (WhiteField), as the check was measured.
- The raw rows go through CoenRigs.Logging's `CsvWriter`.
- `.bonsai\Setup.ps1` is the same in every task repo: each repo needs its own bootstrap.

## Not recommended

- No task-file schemas in preflight: the repo tests (`tests\test_preflight.py`, `tests\test_workflow.py`) already hold the keys.

## Audit round 5 (17 Nov 2026): not recommended

- task-dome.yml and task-bbox.yml as Preflight configs: they use the task-file mechanism.
- SpeakerArray as a Preflight row: it matches its rig.yml key.

## Audit 2026-11-22 (/audit-rigs, pipeline)

Changed (9826ffa): `check_commit` leaves out `src/Extensions.csproj`, so a package bump keeps a pass standing, as app-rig-control's `preflight.check_commit` (P3Q-M1); CI runs `scripts\check-workflow.ps1` in place of the C# 5 and parse steps (P6S-L1).

Not changed, do not raise again without new information:

- None in this repo this round.
