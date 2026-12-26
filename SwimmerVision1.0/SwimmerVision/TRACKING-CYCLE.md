# SwimmerVision 1.0 · calibration and identity review

**Keep this build in coach-guided testing.** Conservative stops and coach confirmation remain in place. A gated local match recovered a few later frames on the same-meet samples without restoring the earlier off-target returns. Coverage is still too thin for unattended tracking. All videos came from one meet.

## Coach workflow

Start with a clear source frame. Confirm the cap, the two surrounding ropes, pool length and starting end. Check the water overlay against the original footage. A cap click is a visual reference for one shot. A results sheet cannot confirm a cap’s identity.

1. Use **Check identity** to jump to the next unresolved stop. The list wraps. **Validation → Check swimmer identity** and the conditional `tracking_stops.csv` export give the affected frame, time, reason and last supported frame. During a reverse pass the last supported frame is later in video time.
2. Step to the first frame where the intended swimmer is identifiable. **Find cap** compares appearance within the same shot. A motion cue requires manual verification. If the swimmer is obscured, leave the gap. A cut needs a fresh selection in the new view.
3. Select the cap and run tracking again. Use **Both directions within shot** when appropriate. A manual correction supersedes the original preset across its requested interval. A failed match stays missing, including where the preset previously had coordinates.
4. Keep official times separate from video measurements. A cap match score is a screen for similarity. It cannot certify identity. A weak automatic score below 0.70, including a local match, cannot support a selected automatic scale or calibrated speed. These checks do not establish joint, depth or speed accuracy.

## What changed

- The previous cycle kept stricter identity gates and paused tracking at jump, occlusion, ambiguity, appearance change, edge and cut. A reciprocal match remained a review candidate at a stop. It could not seed a new track.
- This cycle allows a bounded local recovery only after a jump or occlusion stop, and only while fewer than six consecutive recoveries have occurred. Recovery requires a distinct match to the last accepted patch, a reverse match back to the last supported centre, agreement with the original click, and a unique original-seed search. Ambiguous, appearance, edge and cut stops still wait for a coach selection. Recovered frames are labelled **Local cap match**. Their score is the original-seed correlation.
- A trial that recovered after an ambiguous stop returned a first-sample point 18.5 px from the labelled centre on a cap with a 10 px selection radius. That trial was rejected. Appearance-only gradual tinting also stayed stopped.

## Calibration

The original 15 probes remain development examples. The [new readings](tests/lane_reference.json) cover seven wall windows, three scored frames per window and seven negative probes across six local source recordings. I read the unmarked frames before running either detector. Each pass received a stationary lane-interior point and the known start side. The four target endpoints and the rope positions remained outside the solver. Each measurement is at 640 × 360. A complete pass requires the correct end, both rope heights and all four endpoint errors within 6 px. This operational tolerance permits several pixels of manual reading uncertainty. It has no validated conversion to distance accuracy.

Local recovery does not change the lane detector. The calibration counts below match the previous conservative build.

| Check | Previous detector | Candidate |
| --- | ---: | ---: |
| Both rope heights within 6 px | 23/28 | 26/28 |
| Returned wall maps on positive frames | 13/21 | 14/21 |
| Complete pass | 12/21 | 14/21 |
| False scale on negative centres | 0/7 | 0/7 |
| 5 m transition error, median / max among returned endpoints | 1.35 / 8.85 px | 1.12 / 4.80 px |
| Wall end error, median / max among returned endpoints | 1.68 / 4.60 px | 1.72 / 4.60 px |
| Mapped frames in seven wall windows | 180/273 | 199/273 |

The overhead butterfly view gained a map at all three probes. All three freestyle probes lacked a candidate scale, including a previously misaligned estimate. Two medley and two breaststroke probes also lacked scale. The window totals count returns. Only the annotated centres have measured disagreement. The errors describe different returned subsets.

## Identity

The [first sample](tests/identity_reference.json) and [confirmation sample](tests/identity_confirm.json) contain disjoint windows hand-labelled from undecorated local 1280 × 720 footage by a separate reviewer without tracker outputs. All recordings remain familiar to the project. Prepared clips are alternate edits of the same source races. This is independent annotation of new windows, with no independent venue, season or second rater.

A single seed supplies location and radius. The primary test decodes every intervening frame at 30 fps and supplies no future position or cut label to the tracker. The initial click never counts as a success. Off-target means farther from the labelled centre than the initial selection radius. It is a spatial test, not proof of a switch to another athlete. Readings around spray, glare and distant heads have uncertain centres. A missing reference never counts as an accurate return.

| Sample and method | Readable | Returned | Within radius | Off target | Missing | Median / max error on returns |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First · original detector | 27 | 16 | 7 | 9 | 11 | 25.12 / 201.99 px |
| First · conservative candidate | 27 | 4 | 4 | 0 | 23 | 5.08 / 8.17 px |
| First · local recovery | 27 | 4 | 4 | 0 | 23 | 5.08 / 8.17 px |
| Confirmation · original detector | 45 | 35 | 27 | 8 | 10 | 2.25 / 145.81 px |
| Confirmation · conservative candidate | 45 | 15 | 15 | 0 | 30 | 1.71 / 4.07 px |
| Confirmation · local recovery | 45 | 19 | 19 | 0 | 26 | 1.90 / 4.07 px |
| Confirmation · original with repeated manual seeds | 45 | 41 | 38 | 3 | 4 | 2.00 / 156.88 px |
| Confirmation · conservative with repeated manual seeds | 45 | 35 | 35 | 0 | 10 | 1.66 / 5.50 px |
| Confirmation · local recovery with repeated manual seeds | 45 | 35 | 35 | 0 | 10 | 1.66 / 5.50 px |

The first sample informed earlier motion experiments. The confirmation annotations were kept separate until the conservative tracking rule was chosen. Local recovery was then tested on both samples, so the confirmation set is no longer unused for this change. The two manual-seed rows independently restart from each previous readable point. Intervals range from 1 to 22 frames with a median of just 4 frames. This measures local correspondence under intensive human guidance. It cannot show autonomous recovery or practical annotation time.

On the first sample the labelled continuous returns stayed at 4/27. Two stops moved one unlabelled frame later: cap-1 from 4328 to 4329, and cap-3 from 506 to 507. Those extra frames have no identity label, so they do not count as recovered coverage.

| Confirmation condition | Within radius, conservative | Within radius, local recovery | First local-recovery stop |
| --- | ---: | ---: | --- |
| IM broadside, dark cap near edge | 4/7 | 4/7 | Ambiguity at 2568 |
| Backstroke approach with clock overlay | 2/7 | 2/7 | Cap lost at 1271 |
| Breaststroke pan and cut | 1/7 | 3/7 | Cap lost at 315 |
| Freestyle at the wall, heavy spray | 1/6 | 1/6 | Ambiguity at 640 |
| Butterfly arm recovery | 3/7 | 4/7 | Ambiguity at 448 |
| Overhead, small light cap | 4/11 | 5/11 | Cap lost at 1922 |

Five of the 19 confirmation returns scored below 0.70, including the newly recovered points at 312, 314, 446 and 1921. Those frames can appear as cap locations for review. They cannot support a selected scale or calibrated speed. The candidate returned a position at 0 of 14 first-sample and 1 of 21 confirmation points without readable target labels. The remaining unscored confirmation return is frame 2566, where an arm covered the cap. No scored return was closer to the annotated competitor than the target. Only 12 of 27 readable confirmation points with competitors had a return, up from 10. No general switch rate follows. Both trackers had stopped by the two labelled cuts, so those real windows cannot demonstrate cut detection or reacquisition. Synthetic tests separately check a matching cap across a cut, a hidden gap, an ambiguous neighbour and a shrinking unique cap.

## Tracking and scale together

An exploratory pass on five known wall windows used an initial cap click, known orientation and automatic lane selection for each 29-frame interval. This diagnostic reuses calibration footage, and counts the seed. It measures availability. It lacks independent per-frame identity labels.

| Combined test | Original detector | Conservative candidate | Local recovery |
| --- | ---: | ---: | ---: |
| Cap positions | 94/145 | 75/145 | 80/145 |
| Lane outlines | 76/145 | 61/145 | 62/145 |
| Selected-lane scale | 66/145 | 39/145 | 40/145 |
| Mapped and within 6 px at all four endpoints on 15 annotated frames | 7/15 | 5/15 | 5/15 |

The extra selected map is Nationals frame 3420. The annotated Nationals frames 3416, 3430 and 3444 still have no map, so the 5/15 endpoint check is unchanged. The shortfall matters for live coaching. Correct registration at a stationary probe does not guarantee continuous graphics when the cap moves, the swimmer submerges or tracking stops. In this test the Huggins approach had no selected scale from any of these builds.

## Evidence and reproduction

See the [identity readings](tests/footage-results/identity.csv), [lane errors](tests/footage-results/lane.csv), [window counts](tests/footage-results/windows.csv), [combined measurements](tests/footage-results/combined.csv) and [source, detector and label fingerprints](tests/footage-results/manifest.json). Blank values indicate missing returns or unavailable references. Source frame numbers and prepared-clip frame numbers differ. Use the file named in each reference. The CSV files now describe the local-recovery build. The earlier conservative counts remain in the tables above because the previous after-run JSON files were replaced when this cycle was measured. The before JSON files are unchanged.

From the application folder, the existing environment and recordings can reproduce the candidate checks. Use the first command before the combined check. The optional `--baseline` flag on each script uses the locally preserved snapshot under `.analysis/logs/cycle-baseline`. The paired table generator requires outputs from both versions. The snapshot and video files are local only.

```powershell
.venv/Scripts/python.exe -B tests/footage_cycle.py
.venv/Scripts/python.exe -B tests/footage_cycle.py --confirm
.venv/Scripts/python.exe -B tests/selected_lane_cycle.py
```

The isolated build uses `npm.cmd run build -- --outDir .analysis/cycle-build`. Browser tests use `tests/browser_suite.py --candidate` against the isolated assets. The original served assets and running sessions remain in place. The browser stores data separately for each port. Temporary imports belong to the server session that created them.

## Next decision

Keep conservative stops and manual confirmation while testing. Local recovery is experimental same-meet coverage, not a reason to drop identity review. Before considering a rollout, obtain permission to use recordings from a different venue and camera system, collect independent labels for the same swimmers on both sides of cuts, and agree on acceptable coverage, wrong-return rate and human correction time. Retain the blind results above as historical evidence. Neither heat-level timing performance nor simulated motion establishes readiness for automated coaching.
