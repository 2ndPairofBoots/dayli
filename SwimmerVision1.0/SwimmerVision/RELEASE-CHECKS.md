# SwimmerVision 1.0 verification

## December 25, 2026 · local recovery

The isolated candidate recovered a few same-meet tracking frames after jump or occlusion stops. Confirmation coverage rose from 15/45 to 19/45 within the selection radius, with 0 off-target returns. First-sample labelled coverage stayed 4/27. Combined selected-lane maps rose from 39/145 to 40/145. Annotated endpoint agreement stayed 5/15. All evaluation footage remains from one meet.

| Check | Result | Remaining limit |
| --- | --- | --- |
| Unit tests | 155 JavaScript tests and 28 venv Python tracking, identity, calibration and media tests passed. System Python passed 3 field and meet-sheet tests. Pose screening accepted 43/50 synthetic frames. | The venv still lacks PyMuPDF. System Python still lacks MediaPipe. No packages were installed. |
| Browser candidate | Isolated `.analysis/cycle-build` checks passed for identity stops, UI, Stroke Lab, 3D studio entry, Film Library, auto lane and Nationals. Manual review confirmed Validation coverage copy, the frame 292 identity gap, Stroke Lab proxies, Film Library availability, and simulated 3D labels. | The full 39-script browser suite was not rerun. Live port 5178 still serves the older process and `dist` assets. |
| Identity | Synthetic tests cover shrinking-cap local recovery, hidden-gap refusal and ambiguous-stop refusal. Same-meet confirmation had 0 closer-to-rival returns. | Five confirmation returns scored below 0.70 and cannot support scale or speed. Independent venue validation is still blocked. |

## December 25, 2026


All 33 browser workflows passed across the initial run and targeted reruns. The added Nationals report test covers pagination, review filters, incomplete data and all six local video links. The fresh synthetic replay passed glTF validation with zero errors and zero warnings. Its 55 animation channels follow the source timestamps for all 1,371 frames.

The production build completed with a Vite warning about chunks over 500 kB. All 129 JavaScript tests and eight Python tests passed. Of 32 existing Chromium workflows, 30 passed on the first run. Camera tracking and lane mapping passed after the tests waited for the video import response. Both tests still check the actual on-screen results.

| Area | What was checked | Remaining limit |
| --- | --- | --- |
| Race timing | After a one-frame wall edit, cumulative times, lengths, halves and finish agree. Exports identify mixed timing sources. | A manual wall still depends on the chosen frame. |
| Media | Simulated interrupted uploads and failed proxy decoding. Checked saved film recovery after a missing proxy and removal of saved data in a disposable browser profile. | Existing server processes need a restart to load Python changes. |
| Nationals | 72 local result sheets, 34 events, 3,005 swims and 12,313 length comparisons. Six swims have matched video. All ten camera cuts in the original race were verified. | One split is missing for Stella Chapman. Review Jack Alexy’s 50–100 m and Sean Atkinson’s 800–850 m in context. The elite comparison finds a gap in 2,997 swims, so a flag alone cannot identify a technique problem. |
| Camera maps | All 240 manually seeded intervals tracked. Automatic detection recognized seven of ten starts. Invalid timestamp spans are excluded. | The largest sampled disagreement with the interpolated hand guide reached 14.31 px at 400 × 225. See [pool vision](POOL-VISION.md). |
| Pose and stereo | The model accepted 43 of 50 synthetic frames. On a synthetic 90° elbow, a four-pixel change to one clicked coordinate changed the angle by up to 10.3° despite a zero initial reprojection residual. | Detection counts do not establish anatomical accuracy. The 24 single-coordinate shifts do not test calibration bias or synchronization. |

## Repeat locally

Run from the SwimmerVision application folder. Use the project's Node dependencies, Python environment, FFmpeg and ffprobe. The browser suite needs Chromium. For a fresh test environment install the test requirements and browser once.

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-test.txt
.venv/Scripts/python.exe -m playwright install chromium
```

Run the build before the browser suite. The runner starts a fresh loopback server, runs each selected check in a separate process, returns a failing exit code if any check fails, and shuts down its server. Omit the check names to run the full suite. Use `--browser-python python` if Playwright and the browser fixture dependencies are installed in the system interpreter.

```powershell
npm.cmd test
.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"
npm.cmd run build
.venv/Scripts/python.exe tests/browser_suite.py
node tests/validate_export.js .analysis/browser-suite/sample-analysis.zip
```

For a shorter check using synthetic video, run the following after building.

```powershell
.venv/Scripts/python.exe tests/browser_suite.py check_ui camera_ui lane_map_ui stereo_ui
.venv/Scripts/python.exe tests/pose_test.py
```

The complete review requires the local race, five additional Nationals clips and their checksums, cached vision scans, the December 22 atlas and parsed results. The last command below regenerates the public HTML and CSV files from the local snapshot. Rebuild after regenerating to serve those files from `dist`.

```powershell
.venv/Scripts/python.exe tests/verify_footage.py
.venv/Scripts/python.exe tests/vision_windows.py
node tests/vision_coverage.js
node tests/nationals-report.mjs
```
