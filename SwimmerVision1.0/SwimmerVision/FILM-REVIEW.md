# Finding and reviewing a swimmer’s race

## Which problem comes first?

| Problem | How to recognize it |
| --- | --- |
| Record linkage | A swimmer has several finals, a single video covers multiple lanes, or the timing sheet lists the surname first. |
| Tracking | The correct swimmer is already identified, but the crop jitters or switches lanes during a splash. |
| 3D reconstruction | The cap is in the correct lane, yet the estimated elbows and wrists move implausibly. |

**Start with record linkage.** In this archive, 57 swimmer entries point to just 13 distinct video IDs. A precise track for the wrong lane invalidates the whole analysis. A name searches the index. Opening a verified track additionally checks the recording, swimmer and local availability.

## What to build, in priority order

| Rank and term | Plain meaning and user need | Example | What to ask an agent for |
| --- | --- | --- | --- |
| 1. Embeddability | A video owner can restrict whether a result plays inside another site. This affects “pull videos from a search.” | [YouTube search.list and videoEmbeddable](https://developers.google.com/youtube/v3/docs/search/list) | Search the local index first. For future live search, filter for embeddable videos and verify each event and heat against the timing sheet. |
| 2. Player time | The playback position is a timestamp within a video, which can begin long before the race. This anchors linked footage. | [YouTube IFrame Player API](https://developers.google.com/youtube/iframe_api_reference) | Save the signal separately from the URL’s seek time and subtract the signal before comparing races. |
| 3. Tracklet association | A tracklet is a short sequence of detections believed to belong to one subject. This addresses “auto tracks.” | [ByteTrack](https://arxiv.org/abs/2110.06864) | Check which lane each candidate occupies. Require confirmation after camera changes before joining sequences. |
| 4. Race segmentation | The start, swim, turns and finish have distinct boundaries. This determines which splits are comparable. | [Race Analysis in Competitive Swimming](https://pmc.ncbi.nlm.nih.gov/articles/PMC7795652/) | Use the signal for lap one and wall contact for later laps. Keep the 15 m head crossing separate from breakout. |
| 5. Clean swimming | Race analysts isolate swimming between the start, turns and finish. This addresses short sections such as 15–25 m. | [Review of segment definitions](https://pmc.ncbi.nlm.nih.gov/articles/PMC7795652/) | Report 10 m windows as fixed distances. Call one clean swimming only if breakout and turn evidence support it. |
| 6. Stroke rate | Repeating the same movement landmark gives cycles per minute. This helps explain why a section is slower. | [Image Based Stroke-Rate Detection System](https://www.mdpi.com/2504-3900/2/6/286) | Pair section speed with cycle rate and coverage. Check automatic counts against a manual count before trusting them. |
| 7. Adaptive cutoff | A filter can suppress small fluctuations while reacting faster to fast motion. This addresses a shaky crop. | [One Euro Filter](https://direction.bordeaux.inria.fr/~roussel/publications/2012-CHI-one-euro-filter.pdf) | Benchmark the jitter and delay of a live filter against the centered offline preview on identical clips. |
| 8. Temporal pose refinement | Nearby frames help stabilize estimates of the same joint over time. This addresses a twitching 3D replay. | [SmoothNet](https://arxiv.org/abs/2112.13715) | Preserve source joints and confidence, break at missing evidence, and test whether the wrist still reaches entry at the observed frame. |
| 9. Dynamic reconstruction error | Moving a rigid object of known length tests whether reconstructed dimensions stay accurate in motion. This addresses 3D accuracy. | [Underwater reconstruction study](https://pubmed.ncbi.nlm.nih.gov/17544326/) | Report static landmark error and moving-length RMS error separately for above-water and underwater views. |
| 10. Refraction | Light bends across the water boundary and can displace a reconstructed joint. This matters for underwater angles. | [Underwater reconstruction study](https://pubmed.ncbi.nlm.nih.gov/17544326/) | Validate the submerged volume independently before reporting submerged angles or combining viewpoints. |

These references describe design and validation methods. The current app uses a centered preview filter and bounded limb-length corrections. It does not run ByteTrack, SmoothNet or a live YouTube Data API search.

## What transfers from other fields

- **Video retrieval** contributes embeddability checks and player timestamps. Search metadata alone cannot distinguish lanes, and a results-board timestamp can follow the finish.
- **Multi-object tracking** contributes tracklets and association. Pool lanes constrain motion, but a cut can reverse screen direction or show a replay of an earlier turn. Restart the association at that boundary.
- **Motion capture** contributes calibration volumes and dynamic error checks. Pool footage adds refraction and bubbles. A visually stable pose still needs independent measurements.

## What the workspace does

1. Open **Find a swimmer or add a YouTube race**. Search by full name or paste a timestamped link with a name. Results cover saved profiles, the indexed finals and the local Nationals example. An external YouTube search is available for other names.
2. Choose a result to save and open it. **Maddy Huggins, 2026 Nationals, 200 m breaststroke, lane 6** can open the verified local review directly. For other races, use **Mark** on the linked player or enter absolute video seconds. Use continuous live footage and the same head landmark. Use first wall contact for the end of each length. The time entered for a wall also starts the next length.
3. Mark the signal and final touch, then choose **Use … finish for Pace lines**. On a local race of the same course and distance, select the reference in **Pace lines**. The white line interpolates between marks. Compare like strokes and rounds. The strip remains available when projection scale is missing.
4. For a permitted local recording, **Import local footage** and select the correct cap for each continuous camera angle. **Analyze** can reopen the imported race during this tab session. Reloading loses temporary local sessions. Select **Keep video and analysis in this browser** on import to retain footage and tracking across sessions. Profile links, manual marks and finish references remain in this browser. Removing a saved race also removes its timing.
5. Use **Within-length splits** for frame review. The 25 m course ends its 15–25 m section at the wall. A 50 m course can also support 25–35 and 35–45 m. Source frames, timing, speed, cycle rate and endpoint method are in `within_length.csv` when available. Smoothing changes the preview only.

[YouTube developer policies](https://developers.google.com/youtube/terms/developer-policies) restrict downloading or importing the audiovisual content without prior written approval. [Player requirements](https://developers.google.com/youtube/terms/required-minimum-functionality) prohibit drawing over the embed. Use **Analyze YouTube clip** only with the necessary platform and rights-holder permissions. Choose a start and up to 600 seconds. The local server uses yt-dlp and FFmpeg to index an accessible MP4 excerpt; it does not overlay or extract frames from the embedded player. The clip is temporary unless saved. Live, restricted or unavailable videos may require manual timing or a permitted local recording.

## Breaststroke review

- **Pace lines** uses local speed estimates from continuous calibrated positions (up to 0.5 s). Missing tracks and split-only references show a labelled average. Camera movement alone cannot supply metres.
- **Underwater time** starts at water entry or feet leaving the wall and ends at breakout. Mark those events in the same shot. Distance requires calibrated endpoints. Push-off speed uses the first half-second of calibrated cap travel. A wall-to-breakout estimate includes the turn and is not a push-off measurement.
- **Stroke lab** compares the selected cycle's cap-peak rate and its length split against the 2026 European women’s 200 m final. The finalist rate is a race mean. **3D studio** compares the same event using model timings. Neither view has elite joint coordinates.
- **Refine 2D** is an offline check on four nearby overhead frames from the one Nationals recording. Run `.venv/Scripts/python.exe -B tests/coach_joints.py --export-points` to regenerate `joint-checks.json`. At 1280 × 720 the single pass put 14/24 shoulder, wrist and knee points within 10 px of one reviewer. Mirrored crops, prone orientation checks and reciprocal optical flow put 24/24 within that tolerance. Missing points count as misses. These development frames do not independently establish 95% accuracy. Live tracking, other athletes, side views, depth and simulated motion are not covered by that result.

## What to validate next

- **Identity and coverage.** Maintain a held-out set with the same broadcast covering multiple swimmers. Count wrong-lane selections, rejected matches and track coverage by camera shot.
- **Timing repeatability.** Have two reviewers independently mark the signal, breakout, head crossings and touches. Compare absolute frame differences, missing marks and bias against independently timed walls. At 30 fps a one-frame discrepancy at each end can shift a duration by about 0.067 s. Player timestamps can be less precise.
- **Timing by phase.** Compare 0–15 m, 15–25 m, the middle windows, the final 5 m and 5 m into and out of the turn. Separate dive starts from push-offs. Distinguish slower speed caused by fewer cycles per minute from shorter travel per cycle. Missing coverage stays unknown.
- **Motion quality.** In the supplied Nationals fixture, 1,585 adjacent cap triplets within shots had RMS second displacement of 1.162 pixels/frame² before filtering and 0.386 after, at 640 × 360. The 95th percentile crop shift was 1.58 pixels. This measures smoothness only. The existing `pose-audit.json` reports 8 accepted candidates in 1,747 attempts. That is insufficient for continuous 3D reconstruction. Prioritize synchronized, calibrated side and end views before further tuning the avatar.

## Rewritten brief

Resolve a swimmer’s name to an event, heat, lane and recording. Open a verified lane track when available and retain a timestamped profile link otherwise. Review fixed-distance splits against race-relative references. Stabilize tracklets and visible joints for replay, preserve raw measurements, and validate timing, identity and dynamic reconstruction accuracy separately.
