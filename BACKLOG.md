# Backlog

History is in `git log`.

## Open

- The arena preflight (`src\arena.bonsai`) has never run on hardware. Run it on PINK-ACUTE once its `rig.yml` (on the share since 17 Dec 2026, a draft with 8 CHANGE-MEs) is filled in at the rig (the test fixture's ports and serials are invented).
- Run the bbox preflight on a rig: it has not run on one since the rig lists (16 Nov 2026). The dome preflight has not run headless (a dome run opens the projector full screen).
- A dome stop can be held in BonVision's teardown (`ReplaySubject<OpenTK.Matrix4>` Unsubscribe under the draw chain, GREEN-DOME-2, 15 Nov 2026); `EndAfterStop` ends Bonsai 2 s after the stop meanwhile. Wants full stacks of a held stop (`GraceSeconds` 0 in a scratch copy).
- Thresholds set on a rig.
- The LED arena's tiles on PINK-ACUTE: `ledArena`'s `minLitPixels` (50), `minSeparationPixels` (10) and `maxPlaceErrorCm` (5, half the 10 cm tile pitch) in `config\thresholds.yml` are guesses until an arena exists; set them from the first run's `tiles` in `last.json` (each tile's `pixelsAbove`, `peak`, centroid and `placeErrorCm`, at the `brightness` and `threshold` the check's search found; a lens's distortion shows as place errors growing to the edges), check `tileMapping.settleFrames` gives the LEDs time to change (no tile's light in the next off row, and the first tile at each new brightness not dimmer than the rest), and unplug one tile to see it named. On 18 Dec 2026 the check, then still at rig.yml's `tileMapping.threshold` (128) and brightness (10), saw no tile (dark level 112 with the room lit); it now searches for its brightness and threshold as the task does: prove it on the rig. Its first run with the search (08:50) read tile01 dim at every brightness, measured before the arena showed it: each state now counts `settleFrames` from the arena's Bitmask shown line (`shownHarpTime`), so prove that too (`shownHarpTime - sentHarpTime` about 20 to 30 ms, tile01 peaking with the rest at the brightness found) and then lower PINK-ACUTE's stopgap `settleFrames` 15 to what the camera needs, once the task's TileMapper also counts from the arena's answer (coen-arena-localization; it counts from the send). `maxRotationDeg` (10) is a first guess: set it from real arenas' `cameraRotationDeg`.
- The place check's consensus takes half `maxPlaceErrorCm` (lib-coen-rigs `led_arena_fit.CONSENSUS_SHARE`, the fit app-rig-control's LED map also calls since 19 Dec 2026); the task's `ArenaCoordinates.Consensus` takes the whole half-pitch, which a row shifted one tile with a tile dark can fool (18 Dec 2026, README): move it to half.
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
