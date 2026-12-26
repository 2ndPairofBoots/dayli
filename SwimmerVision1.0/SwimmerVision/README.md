# SwimmerVision

[Calibration and identity cycle](TRACKING-CYCLE.md) · [Independent frame checks and comparison data](tests/footage-results/manifest.json)

For the current experimental build, use **Check identity** in the shot controls to jump to an unresolved stop. Confirm the cap on a clear frame within the shot before restarting. The Validation tab lists the stop frames and reasons. An unresolved stop is also included in the export. A motion cue in **Find cap** is an option to inspect. A **Local cap match** can continue a track for a few frames after a jump or occlusion. It still needs identity review, and a score below 0.70 cannot support scale or speed. Ambiguous, appearance, edge and cut stops still wait for a new selection.

[Coach workflow and current evidence](COACH-REVIEW.md) · [Screen and link map](APP-MAP.md) · [Version 1.0 checks and measurement limits](RELEASE-CHECKS.md)

A local, single-swimmer race workspace. On this computer the default session opens Maddy Huggins in lane 6 at the 2026 Toyota National Championships. If the matched recording is absent, the app opens a synthetic 100 m freestyle race.

[Huggins analysis](Huggins-200m.zip) · [Validation and results](VALIDATION.md) · [Synthetic analysis](sample-analysis.zip) · [Demo preview](preview.png)

[Feature inventory and cuts](FEATURES.md) · [Pace line design and sources](PACE-LINES.md) · [Camera calibration and accuracy](CAMERA-CALIBRATION.md) · [Five Nationals camera tests](NATIONALS-TESTS.md)

## Select a swimmer and map the lane

Use **Find a swimmer** and choose a race. With the matched local recordings available, the five additional Nationals finals open at a mapped frame with the swimmer’s lane and published splits. Maddy Huggins has a reviewed lane 6 track. An indexed result board can supply a lane number even when a reviewed map is unavailable.

For an upload, leave **Lane number** blank. If the app recognizes an indexed results board, choose the swimmer from the list. On a clear above-water frame, click the cap. **Auto-map lane** highlights the two surrounding ropes in mint when visible. Check the outline and select **Run tracking**. The app checks each tracked frame independently and hides the outline when the evidence is weak. To correct the selection, use **Clear clicks** and click the intended cap. Uncheck **Auto-map lane** to track without the outline.

The outline alone cannot identify the swimmer by name, infer an official lane number or measure distance. The experimental wall scale needs independent pool landmarks. Check both ropes, especially after a camera change. Use manual landmarks for speed and **Map lane** for a custom distance scale. Editing just the lane label keeps your existing track.

## Save races by swimmer

Open **Film library** in Video analysis. Create a swimmer profile, open **Attach a YouTube race**, and paste a video link with a race label. Timestamped links open at the saved point. Select **Save to profile** on a Performance footage result to prefill the race. Reopen a swimmer in the same browser to find their saved links. The embedded player requires internet access and YouTube playback permission. Tracking and frame analysis use a local recording.

For a local race, choose **Import video** and select **Keep video and analysis in this browser** to save a copy with a swimmer profile. A background check looks for one of 13 indexed Pan Pacific finals boards in the final 40 seconds of uncropped 16:9 footage. Check the suggested swimmer and lane. A board match identifies a result, not the cap's pixel position. Select a cap to start tracking a new shot. **Analyze** reopens saved footage and analysis. After the local server restarts, the browser can re-index the saved copy.

## Automatic camera registration

Select the cap and leave **Auto-map lane** on. Open **Pace lines** to select a reference. Check the starting side and **Show scale**. With sufficient evidence around a red 5 m rope transition, the app can map the visible part of the lane as the camera moves. For correction, use **Map lane → Find pool → Track camera** or specify four known corners. See the [held-out scale check](LANE-EVALUATION.md) and [pool detection and lens correction](POOL-VISION.md).

## Test the camera on Nationals races

Open **Film library → 2026 Nationals · Camera tests** to inspect five locally prepared races. The clips load at a mapped wall, with the scale on and no swimmer assigned. The local server checks which prepared clips are available. See [test data and tracking results](NATIONALS-TESTS.md) for source frames, preparation commands and limits.

## Compare video with another swim

1. In Video analysis, choose the correct division and use a 25 m or 50 m pool. Mark Start and Finish. Add each wall for a better estimate.
2. Open **Pace lines**. Choose A for a solid reference or B for a dashed one. **Water · White** and **Water · Gold** blend with the recorded pool and carry through to Lane follow. Use **Plain guide** for unusual pool colors, dark footage or a graphic that should remain visible over foreground objects. See [how the broadcast line works](PACE-LINE.md).
3. Under **Add race times**, enter cumulative times at equal distances, including the finish. For example, enter `32 69 107 146` for four 50 m checkpoints in a 200 m race. **Save video times** stores the open video's marked times so you can use them after importing a different recording.
4. The dot tracks estimated video progress and the ticks track reference progress. Ahead and behind describe the reference relative to the video. Finish-only entries assume even speed over the entire race. The dot can differ from the tracked cap.
5. Use **Map lane** for a different angle. Use the outer boundaries for a pool-wide line or the ropes around one swimmer for a single-lane line. Only the displayed video needs calibration. Enter two visible distances from the starting end, then click points 1 and 2 on one side of the lane. Place points 3 and 4 at those same distances on the opposite side, in the same direction. Click **Apply**. A fixed map applies within the shot and reverses at each wall. For a pan, uncheck **Fixed camera** and use **Track camera** for a short run or **Apply** on two frames with the same landmarks in the same order. Use **Show scale** to check the alignment. Remap after cuts.
6. A comparison can use another pool, lane, camera angle or resolution. Both races must use the same course length and race distance. Local profile races supply wall times and any marked within-length crossings. **Track** with two landmarks and **Next scale frame** also work. When the reference leaves the visible calibrated span, use the progress strip.
7. **Clear** removes the comparison from the screen. Manage or back up saved event times in Performance → Race data. The overlay is for playback only.

## Run on this computer

Double-click **Start.cmd** in this folder. When the server is running, open **[http://127.0.0.1:5178](http://127.0.0.1:5178)** in Chrome or Edge with WebGL 2 enabled. If the server is already running, just open the link. Ctrl+C in the server window stops it.

A fresh setup needs Python 3.12, Node.js 24 with npm, and FFmpeg with ffprobe and libx264 on PATH. The launcher installs missing project dependencies on first use. The model and demo are included. On another system, from this directory run the following commands, activating the virtual environment for the platform.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci
npm.cmd run build
.\.venv\Scripts\python.exe server.py
```

The Python server serves the compiled interface and the local analysis endpoints. Rebuild after changing the JavaScript, CSS or HTML and restart Python after backend changes. Opening index.html from disk will not run the application.

**Privacy and storage.** The browser sends footage to the Flask process on this computer only. Analysis, fonts and model inference are local. No cloud upload is used. Limit each import request to under 2 GiB. The server deletes the input copy after indexing, and keeps a silent proxy in a temporary folder until normal shutdown. A forced stop may leave temporary files. The original stays untouched. Temporary session edits live in the open tab. If you opt to save an import, the original files, tracking, timing and lane mapping stay in this browser's IndexedDB on the same origin. Removing that race deletes its saved copy. Clearing site data also removes it. Browser storage can run out or be evicted. Export before refresh, reconfiguration, switching clips or closing the tab.

## Choosing a section to review

The comparison panel highlights the largest slower length and separately suggests a phase to inspect on video. Each gap must exceed the combined duration of one frame at each endpoint, even after removing any one reference swimmer and recalculating the median. Open **Evidence** for the frame numbers, timing margin and source timings. If no section qualifies, the comparison table remains available.

Only phases without a marked camera cut qualify for technique review. Mark cuts before reviewing imported footage. Check that the swimmer is visible throughout the clip. A slower section alone cannot explain its cause.

**Download section comparisons** includes the selected role (timing or clip), the lowest and highest gaps after omitting one swimmer, and a stable flag for the timing check. A stable timing gap can still cross a cut. The range measures sensitivity to the reference group and does not account for tracking or calibration errors.

## Review Maddy Huggins

[USA Swimming broadcast](https://www.youtube.com/watch?v=UDf4fPLXZOQ) · [Official results](https://www.swimmeetresults.tech/USA-Swimming-Toyota-National-Championships-2026/260728F009.htm)

Open the [lane 6 workspace](http://127.0.0.1:5178/) at 02:14.90. The wide view shows the field and the second view follows the selected cap or the estimated lane area. Solid brackets mark a reviewed cap or short template match. A dashed ellipse shows an approximate area. A blank crop means the preset has no location. Use **Validation** to jump to any shot and see coverage. Use **Race analysis** for length and cycle intervals.

| Source time | Review point |
| --- | --- |
| [00:08.70](http://127.0.0.1:5178/?frame=261) | Estimated start from the TV clock |
| [00:09.73](http://127.0.0.1:5178/?frame=292) | Underwater identity gap |
| [00:15.47](http://127.0.0.1:5178/?frame=464) | First surface shot, lane framing resumes |
| [00:41.27](http://127.0.0.1:5178/?frame=1238) | 50 m marker. [Lane and split graphic](http://127.0.0.1:5178/?t=44.5) |
| [01:18.27](http://127.0.0.1:5178/?frame=2348) | 100 m turn, overhead cap track and kick review |
| [01:55.77](http://127.0.0.1:5178/?frame=3473) | 150 m marker |
| [02:35.13](http://127.0.0.1:5178/?frame=4654) | Finish marker |

In **Race analysis**, compare the middle 20 m of [length two](http://127.0.0.1:5178/?frame=1557) and [length four](http://127.0.0.1:5178/?frame=3800). Select a row to highlight the exact interval. The mint chart shows averages for seven 10 m sections and ten individual cycles. The split average is the fallback. A section's estimated distance per cycle uses speed and local rhythm. An individual cycle uses cap distance between the same two frames. Select a metric card for its method.

Review the [100 m approach](http://127.0.0.1:5178/?frame=2247), [visible pullout kick](http://127.0.0.1:5178/?frame=2490) and [estimated breakout](http://127.0.0.1:5178/?frame=2514). A gold bracket shows the 5 m rope zone at calibrated frames. Edit rope crossing, kick and breakout frames in the event log. Surface kicks stay separate from underwater kicks. Counts are partial. The race ZIP includes `rope_sections.csv`, `visible_kicks.csv`, `overhead_landmarks.csv` and `scale_checks.csv`. See [Validation](VALIDATION.md) for uncertainty and measurement conventions.

Use `?frame=4047` for a zero-based frame or `?t=134.9` for source seconds in the first 160 seconds. The four wall times are aligned to official results. **Broadcast** lets you preview the complete recording, browse replays or analyze a selected interval as a separate clip. Slow motion is excluded from the live timeline. Save your export before switching. The original video's saved clip ranges are stored in this browser.

Click the cap in the wide view to correct a selection. Check the proposed matches from **Find cap** before using them. A template score measures visual similarity. The original ten shot boundaries stay fixed. You can mark additional cuts. Use the event log to adjust visible cap peaks or contacts. This preset estimates rhythm from successive visible cap peaks in the same shot and length, at most 2 seconds apart. The conventional hand-event definitions below apply to regular imports. Export includes a frame-by-frame `lane_review.csv` and a shot summary in `shots.csv`. The preset has no validated 3D track and omits the GLB.

The preset requires the exact local file `.analysis/race.mp4` with SHA-256 `5989c103693595f9510a75f0e36cbf1d169d7ee6196a1d9e0130f8647b09f80a`. Restart the server after restoring it. Other encodes can have different frame timing. Import them separately and mark the swimmer again. Neither export contains the broadcast.

## Review the sample

Open the [synthetic demo](http://127.0.0.1:5178/?demo) to try the orbitable avatar, calibrated speed displays and animated GLB export.

Start at 10.28 s. Drag the timeline, click a purple cycle point or jump to an event. Space toggles playback. Left and right arrows step exactly one indexed frame. Drag the 3D view to orbit, scroll to zoom, or choose a camera. Select the pose badge for per-joint scores. Trail shows recent wrist paths relative to the swimmer.

Select **Race analysis** and click a length, phase, half or cycle. The shaded interval appears on the timeline and chart. Choose **Loop** to repeat the selection, or choose different endpoints. Click Loop again to stop repeating. The end marker is exclusive during looping. Metric cards open their measurement details. The event log below the chart lets you change a marker's frame or remove it. The gear menu can reset the demo.

## Analyze your race

1. Choose **Import video**. Set the course to 50 m, 25 m or 25 yd. Use whole lengths and enter race distance in that unit. Choose the stroke. The lane number is optional. The cap click selects the swimmer. A second angle is optional. For an event visible at 4.0 s in the main clip and 5.2 s in the other clip, enter **+1.2 s**. This gives a synchronized inset for visual review only.
2. Review automatic **Cut** markers in the event log. Add missed views or remove false detections before tracking. Changes to cuts clear tracking results and retain selections for a rerun. An edit that removes race time invalidates intervals spanning it. Use a continuous race clock for splits.
3. Pause on a clear frame and **click the cap center** in the source video. Adjust the target radius to include cap texture and some edge contrast. Select the image plane and travel direction. The first selection starts forward tracking. Frames before it remain untracked.
4. For distance, click two known positions A and B along the swimmer's lane, on the same plane as the tracked point. Enter *cumulative race distance* increasing in travel order. For example, on the return length of a 100 m long-course race, the turn wall is 50 m and the finish wall is 100 m. Landmarks can be closer together. Only positions between them are used. Use a broadside view with near-uniform scale. Skip both clicks for identity and pose tracking without distance. Never assign guessed distances to pixels.
5. Check **Fixed camera** for a stationary view. Otherwise background features are used to estimate translation, rotation and uniform scale frame by frame. Choose **Infer pose locally** for the optional single-view pose model. This costs additional time. Click **Run tracking**. Short clips at normal speed work best.
6. Inspect the target and gaps. Click the cap again at a correction frame to add a fresh selection. Use **Track → Edit frame** to redo earlier points or remove a selection. Recalibrate at each turn, camera change, above/below-water transition or significant perspective change. Mark a cut at an unusable interval's first frame and select again when visibility returns. Do not project an above-water scale onto a submerged subject through a refracting interface.
7. Pause and use **Add event** for the visible cue, entry, breakouts, arm events, underwater kicks, turn onset, wall contacts, push-offs and finish. Mark every intermediate wall in order and reserve **Finish** for the final touch. If a boundary is missing, review lap numbering and omit unsupported summaries. Events are manual except automatic cut suggestions. Review the event log after edits. Enter official cumulative times and independent annotations in **Validation**.
8. Choose **Export** to download a ZIP. It includes measurements, events, cycles, splits, segments, settings and pose_mapping.csv. If any frames have supported poses, include replay.glb. The GLB uses animated rigid mesh parts in a swimmer-centered coordinate system. An unavailable frame scales the root to zero. A STEP key is used per source frame. The mapping records source timestamps, animation seconds and joint visibility. The ZIP does not include video or a reloadable session.

## Measurement conventions

| Quantity | Operational definition |
| --- | --- |
| Time | Source presentation timestamps from ffprobe, zero-based frame order. Silent H.264 proxy, maximum 1280 × 960, checked against source timestamps with a 2 ms tolerance. The playhead shows video time. Elapsed race splits subtract a visible cue. Official times are separate references. |
| Position | Center of the selected cap patch, projected onto the A–B axis in image coordinates with linear scale. This is a head reference. It can move relative to the center of mass. A manual seed has score 1 by convention. Other scores are normalized template or local matches, not probabilities. |
| Speed | Local least-squares slope of position against timestamp within ±half the selected window. Default 0.64 s. At least three points spanning 45% of the window. No fit across a cut, changed anchor, missing position, or adjacent times 0.26 s apart or more. Reverse slopes are withheld. Peak is the largest valid slope, including eligible one-sided edge fits. A labeled split average uses known length divided by time. |
| Surface cycle | Freestyle and backstroke use left entry to next left entry with one intervening right entry. Both sides count separately as entries. Butterfly uses simultaneous hand entry. Breaststroke uses full forward extension. Use the first visible frame of each event. Mark only surface strokes. Cycles over 5 s, intervals crossing a cut or marked underwater event, and incomplete pairs are omitted. |
| Rhythm and distance | Duration is end PTS minus start PTS. Cycles/min = 60 / duration. Distance per cycle uses the same two positions in a single segment. Published at the closing frame. Averages use available complete cycles. A previous cycle remains labeled until the next valid one in the same length and shot. |
| Lap and pacing | One length between cue, wall or finish events. First vs second half uses a wall at halfway or the first tracked midpoint crossing. Half surface speed is the arithmetic mean of complete cycle speeds in that half. Lap surface speed is the breakout-to-turn-onset or breakout-to-end endpoint average. |
| Start, turn and finish | First frame of cue, water entry, initiation of turn, wall contact, feet leaving wall and final touch. Breakout is first head emergence. Mark the same kick phase each time, such as maximum downward foot excursion. Tempo uses 60 × (count − 1) / first-to-last kick seconds. Underwater speed uses water entry or push-off to breakout. |
| Crossings | First supported frame at or past the reference distance. Approach covers the final 5 m before a turn, exit the first 5 m after wall contact. Cue or wall to 15 m uses the same convention. Convert meters to yards using 0.9144 m/yd. These are measurement windows, not rules judgments. |

For method choices, limitations and test commands, see [VALIDATION.md](VALIDATION.md).

## World race atlas

Open /atlas.html from the local server. The dated public/atlas snapshot contains the first 100 World Aquatics marks in each of 70 individual categories. Ranking uses one best mark per person ID including officially listed splits, with competition ranks and ties through fifth. Results are provisional as of retrieval. Flags at 1050 AQUA points are a review heuristic. The separate US Nationals podium uses the linked official results.

Run .venv/Scripts/python.exe rankings.py then .venv/Scripts/python.exe publish_atlas.py and npm.cmd run build to refresh the current calendar year. Raw responses are cached under .analysis/rankings by day. Publication requires all categories. Keep old dated folders for historical access. Run npm.cmd test and, with Playwright installed, python tests/atlas_ui.py after building.

In segments.csv a negative delta means ahead of constant pace at that checkpoint. Only shorter split marks matched by swimmer, heat, course and date are used. Interpolation is for visualization only. The 3D markers carry timing information only. No athlete pose, underwater movement or stroke measurements are derived from rankings.
### Timing books and pacing exports

For 2026, use Python with PyMuPDF 1.28.2 for the publication step. Run python timing_books.py to fetch the OMEGA results books for Beijing and Pan Pacific, then python publish_atlas.py. Neither package nor PDF downloads are required to view the published app. Source links in the rows point to exact PDF pages. Matches require meet, date, event, athlete, result and plausible checkpoint sequence. Explicit first-leg mappings and athlete name variants are in timing_books.py. OMEGA timing supersedes the sparse ranking checkpoints where available. Preserve the two PDFs under .analysis for repeat runs.

The standalone ranking excludes World Aquatics split tags and confirmed relay lead-offs. Unidentified lead-offs can remain. The default ranking retains both. Pacing CSV includes athletes in either ranking. A positive second-minus-first value means a slower second half. The closing interval starts at the last recorded checkpoint and may span multiple lengths. Never compare closing speeds without checking the interval and stroke. Blank fields mean insufficient evidence. Intermediate marker positions are linear estimates, including between 25 m checkpoints. No pose measurements were added from the timing sheets.

## Stroke lab

Open /strokes.html. The lab uses the verified local Nationals recording and original annotations. Selections follow the original cap-to-cap intervals, not unsaved workspace edits. The phase slider maps 0–100% onto each interval independently. Each bar in a length has height proportional to cadence, with green indicating a marked spread. Rates are total observed cycles divided by their summed duration. No missing cycles are counted. The CSV has frame numbers at 30 fps. Marker sensitivity bounds combine endpoint extremes and are not statistical confidence intervals.

The eight overhead skeletons are separate exploratory MediaPipe estimates. The app does not use them in stroke metrics or the atlas. Source frame 2493 shows a hand placement mismatch even with high scores. The camera-relative model has no water refraction correction or independent depth measurements. Reproduce the inspection set with .venv/Scripts/python.exe inspect_poses.py and rebuild. Run npm.cmd test and python tests/lab_ui.py with the local server running and Playwright available.

## Race simulator and coaching review

Open /atlas.html. Select a course, ranking category and distance. Choose up to five reference races in Race simulator, then enter a finish time or evenly spaced cumulative splits, including the finish. Enter times in seconds or m:ss.xx separated by commas. The pool uses fixed-depth markers with constant speed between recorded checkpoints. Underwater is a camera view. It does not estimate depth or underwater swimming velocity. The rankings table stays separate from your simulated lanes. The performance review compares elapsed times over shared intervals only. Positive differences mean time lost. Its CSV records the interval and cumulative differences.

From the workspace, import a video, select the metric pool and event, and mark Start, each Wall and Finish. Choose Women or Men and click Compare race. The atlas opens in another tab using a local session copy of the timing data. Without complete wall markers, the comparison uses only the finish. Footage stays local. Imported video observations are listed separately from comparisons against ranked swims. Partial timing does not distinguish start, turn or finish technique. The example Nationals preset uses official timing plus estimated rope crossings.

For new tracking runs, quality.js checks direction relative to the anchor, cap score, torso confidence, limb lengths and sudden jumps. It applies stricter confidence thresholds to submerged frames. Failing poses are suppressed from workspace playback and export, while cap observations remain. This is heuristic filtering of the existing model. No new model was trained. The separate static Stroke Lab preserves example errors for review.

### Data maintenance

From SwimmerVision, run python rankings.py, python publish_atlas.py, then npm.cmd run build for the current season. Run python history_atlas.py to resume annual World Aquatics top-five snapshots for 2016 through the previous year. A missing event-year means unavailable or pending. Each record includes its source. The history job saves after each successful batch. HTTP rate limits and gateway failures can delay completion. Retrying fills missing event-years.

Run python discover.py with yt-dlp on PATH to search public video metadata by event and competition. Cache entries live in .analysis/discovery. No private athlete data is sent. Title matches can refer to other races, heats, relays or highlights. No public videos are downloaded. Check the result and round before marking a candidate in the local browser. Both background jobs update public/atlas and dist/atlas incrementally. Reload the atlas to see new results. The dated ZIP is a static snapshot. Use the race library JSON downloads for current coverage.

Tests include npm.cmd test, python -X utf8 tests/studio_ui.py, python tests/atlas_ui.py, python tests/import_ui.py and python tests/nationals_ui.py. Browser tests use Playwright and the local server at port 5178. The cross-season browser test uses the 2016 men's short-course 200 m medley results.

## Full-body technique simulator

Open /technique.html or follow Full-body simulator in the race atlas. Only the discipline, distance and course are carried over. The swimmer is an original procedural illustration. No identity, meet time or measured joints are used. The controls adjust total race time, cadence and assumed breakout distance. Equal-duration lengths, simplified starts and turns and a fixed stroke model are intentional limitations. The displayed distance is race progress, not a measured head or hip coordinate. Export race GLB saves the entire simulated swimmer motion with linear interpolation and up to 12,001 samples. Video exports keep discrete frame timing and do not interpolate through unsupported observations.

The Validation tab groups pose coverage into source intervals separated by evidence status, anchor or camera cut. Exported analyses include pose_intervals.csv. For the original broadcast, .venv/Scripts/python.exe scan_nationals.py regenerates the local per-frame candidate file and runs node audit_poses.js to produce public/huggins-pose-coverage.csv and pose-audit.json. The offline inspection screen requires all joint scores of at least 0.55 in addition to the per-frame geometry checks. It does not validate depth or certify anatomical accuracy. The Stroke Lab shows the pass count and separately labels the two rejected examples. Run npm.cmd run build after regeneration.

Use npm.cmd test and python -X utf8 tests/technique_ui.py with the local server running for simulator checks. The example archive contains all four strokes and an individual medley.

## Paris 2026 performance analysis

Open /atlas.html?race=LCM-F-200-BREASTSTROKE&example=nationals for the Huggins comparison. Use the Paris final table to choose another recorded final. A swimmer's season best can be a different race. The simulator uses the selected final's timing checkpoints, including those labelled FFN, independently from the official top-five table.

The OMEGA Paris results book is available at https://bohpraha.cz/vysledky/2526.pdf. The additional source is the Fédération Française de Natation, Centre de Support à la Performance, Paris 2026 finals analysis at https://www.ffnatation.fr/sites/default/files/2026-08/Livret%20analyses%20finales%20CE%20Paris%202026.pdf. The numeric transcription in paris-ffn.json was matched on event, name and finish time to final-round timing sheets. Page numbers in that JSON identify the timing sheet, not the analysis booklet. Only exact matches are joined to the date snapshot. These are secondary analysis figures, not validated 3D trajectories. Missing metrics stay empty. The athlete count is distinct from the number of race profiles.

The first 15 m begins at the start cue or preceding wall. Last 5 m is the approach to the wall, including the finish on the final length. Middle 30 m is calculated by subtracting those two intervals from the wall time. A positive comparison gap means the local swim took longer. Independently rounded values can differ by 0.01 s. Individual video annotations and FFN measurement conventions introduce additional timing uncertainty. Exit distance is measured to the report's stroke-specific first-stroke landmark, not necessarily first emergence. Stroke counts are the reported arm stroke counts, while frequency and distance per cycle are averages per complete cycle. These figures should not be interchanged. The technique CSV contains the available per-length arrays in chronological order, with distances in metres and times in seconds. The segments CSV retains only original timing checkpoints.

## World Cup timing and archive coverage

The 2026 timing import includes Baku, Tashkent and Astana. The World Cup matches require the city as well as event, name, date and time. The Tashkent sheet on page 32 reports CLB for Luke Barr's 51.05 while the ranking reports USA. The exception applies only to this result.

In the Paris final analysis, select a swimmer and use Compare final when a faster archived swim exists. The two lanes retain separate checkpoints. Choose the benchmark in Performance review to change which race is compared with your lane.

After refreshing results and history, run python package_atlas.py to rebuild the dated ZIP with a per-event coverage.csv and a snapshot of the available historical results.

## Quality controls and comparison exports

Rankings retain the raw marks. Flagged results have review notes and stay out of automatic simulation lanes and performance feedback. See review.csv and the unflagged statistics in benchmarks.csv. Unflagged statistics describe only unflagged members of the original ranked group. They do not promote sixth place. reaction_s in the core archive excludes secondary meet data.

Optional U.S. meet splits use the HY-TEK pages at https://www.swimmeetresults.tech/ . The host identifies them as unofficial. Run python meet_sheets.py --download after publishing the 2026 snapshot to cache missing pages. The publisher also reads existing cached sheets. An event and result ID together identify a race. A shorter split can share the parent result ID. The import checks session date, course, distance, sex, stroke, full normalized name, finish column, intermediate times and potential duplicate matches. The index date is the session date, independent of the event file name. Supplemental rows cover 50 m intervals, including in a 25 m pool. The opt-in toggle augments the simulator. Official files and wall coverage counts stay separate.

The video review panel accepts independent pairs in seconds from two reviewers of the same landmark. Use the same protocol for each pair. The chart is a descriptive Bland–Altman check. Small samples, repeated measures on one athlete, shared bias and varying error with speed limit interpretation. No independent validation dataset is bundled. See https://pubmed.ncbi.nlm.nih.gov/39598962/ for a swimming validation example.

Observations CSV uses the analysis clip's zero-based frame indices. Time columns use seconds, speed uses m/s and cadence uses cycles or kicks per minute. Measurements without observations stay blank. Compare a marked breakout only to a matching definition. A federation stroke exit and head emergence may be different landmarks.

Pacing options in the technique simulator allocate the same total time across lengths using normalized synthetic weights. The start, build and finish patterns are illustrative. Their joint motion and timing are independent of archived athletes. Labels on length buttons show individual durations. Selecting a length seeks its start.

## Performance lab

Open http://127.0.0.1:5178/performance.html. Profiles join athlete IDs within event, course and division. Search includes historical names. A profile best is limited to available results. Earlier seasons contain only the top five with ties. The current-season archive contains up to 100 performances per event. Review flags are excluded. The toggle for identified splits also removes known lead-offs, but historical relay identification may be incomplete. Points sort the event list. They may use different annual scoring tables.

The race selector initially prefers an available current-season race with all intermediate wall times. The fastest archived mark may be from another season. For comparable pacing, the planner uses observed checkpoints only, with no interpolation. It reports the mean absolute difference in percentage points between interval shares of each finish time. These comparisons exclude identified relay legs, splits and review flags. Surface cadence is an estimate using the entered speed divided by measured distance per cycle.

Enter a target and optional cumulative times or choose Plan from these splits in the atlas. The Nationals example uses 2:26.42 and a target of 2:24.42. Scaled targets preserve the selected swim's length proportions to rounding precision. Generic 3D demonstrations are available for even, fast-opening and build-speed targets within the simulator's time range. The moving surface is a visual approximation. It does not calculate drag or propulsive force.

Film candidates share local review labels with the race atlas. Matched final links provide event-level evidence, not frame-level verification for every swimmer.

## Compare personal races

Open /performance.html#raceData. Select the event and course. Use an archived swim, paste a finish or cumulative times, or import splits.csv from Video analysis. A simple CSV with distance_m and elapsed_s also works. Use one checkpoint per row and include the finish. Check the course, category and stroke, especially for older files without event information.

Add to comparison saves a local copy with an optional label. New entries need no dates or rounds. The planner can use the current input without saving it.

After two entries, Compare two races shows the selected swim minus its baseline. A negative change means a faster interval. The bars use shared checkpoints only. Running gaps accumulate from the start. A finish-only comparison does not estimate missing splits. Download the CSV for an independent review. Three decimals preserve the accepted input resolution and do not establish measurement accuracy.

Use Back up or restore this event to download the current event as JSON. Choose the same event on another device before restoring. Existing equivalent entries are skipped. A conflict for the same label stops the import. Older entries keep their dates and rounds. It does not include video or athlete footage.

## Personal pool replay

Open /performance.html#planReplay to try the 200 m Nationals example with a two-second improvement goal. It does not save any times. In the planner enter your own cumulative times to replay lane A against the goal in lane B. In Race data, choose two saved swims for the same event to replay the selected swim against the baseline.

The two markers use the same race clock. Playback starts on demand. Drag the time slider, change playback speed or jump to the later arrival at any shared checkpoint. The time gap stays at the most recent checkpoint reached by both lanes. Markers interpolate at constant average speed between shared times and stop at the finish. A return to a wall without a shared split is an estimate. The replay does not model acceleration, turns, reaction or body motion. Displaying milliseconds preserves entered times and does not imply measurement accuracy.

## Field benchmarks and pacing study

Open /performance.html#bench and use Browse all events. The main snapshot is 22 December 2026. The deeper World Aquatics BEST_TIMES request was retrieved on 23 December 2026. The event key plus result reference identifies a swim across these two feeds. field-2026.csv and field-2026.json retain rankings through 50th place, including ties. The 3,516 entries include 1,047 additional performances in extended.json. The original 7,000 rows and top-five tables remain unchanged. The deeper list includes splits. Rank 50 is an elite cutoff and gives no general-population percentile.

Run python expand_field.py 2026 to resume collection of missing event lists. Run python field_extension.py to match the extra swims against the cached timing books and recompute the 2026 study. Run python field_study.py to recompute distributions from cached matches. Run npm run build and python package_atlas.py after updating data. The app has separate files for the study, primary feed and ranking extension. The original pacing-study.csv describes the earlier 7,000-row experiment. Use pacing-validation.csv for updated estimates.

The pacing field includes one fastest eligible complete swim per athlete per event. It requires matched timing sheets and excludes identified splits, lead-offs and flagged swims. Each length's share is its duration divided by that swim's finish. P10, P25, P50, P75 and P90 interpolate sorted observations at (n−1)p. SD describes the sampled population. The field-average planner rescales the mean shares to the requested finish. Single lengths do not support pacing comparisons. Each technique metric uses its own available sample. Means and percentiles describe a selected elite sample.

In pacing-validation.csv, mean absolute errors are seconds per length at a known finish time. Each test removes one athlete. The transfer test also removes results from the same meet and city, retains at least five peers, then selects each peer's fastest remaining eligible race. The means compare distributions of race time, without establishing that changing a particular swim will improve performance.

The exploratory two-means screen requires 16 swimmers, four lengths, at least five swimmers per group, silhouette of 0.35 or higher and more than 5% lower held-out error than a single field. For each test, training excludes the held-out swimmer. The first length's share of the known finish selects a group. Error is the mean absolute difference in percentage points between estimated and actual shares of the time remaining after the opening length. No category passed every screen. These thresholds are product choices for exploration, not validated biological cutoffs.

## Automatic race review

Open Video analysis and choose Race review. The included Nationals example has manually reviewed cap tracks. Its head-lift suggestions are timing cues, not verified breaths. The demo is synthetic.

For a personal race, import a local video with permission and mark the start cue, each wall and the finish. Click the cap in a clear shot. Set travel direction and enable local pose inference to suggest wrist events. In a fixed side view, enter the horizontal waterline as a percentage of image height and check the yellow guide. The scanner looks for sustained cap emergence, reversals and possible head lifts. A reversal is only an approximate turn cue. A breath requires visible evidence. Refresh the cap selection after cuts, turns or changes of camera or medium. Weak matches and gaps interrupt detection.

Choose a suggestion to cue the frame. Step through the source, choose Use current frame and save the corrected event. Dismiss false matches. Only saved events enter the log. To measure wall-to-breakout distance, calibrate the cumulative distance along the lane and confirm the breakout. For long-course races, mark 15 m and 45 m on each length if the track does not support those crossings.

Choose the ranking category in Race review. Each section compares against the median of the fastest eligible archived swims with that section recorded, using three to five distinct swimmers per section. Excludes flagged swims, identified relay leads and splits. Sections can use different reference groups. A positive gap describes the observed time difference. Sections overlap, and a difference does not establish a technical cause or a guaranteed time saving. Select a row to cue its frame range or download the comparison CSV.
