# Pool recognition and camera tracking

## Use the controls

Open **Video analysis → Pace lines**. **Show scale** displays a ruler on the wide view before you enter any times. Use **Next scale frame** to inspect the next available map. Following a swimmer's cap and registering a camera are separate operations.

- For new local imports, set **Start on left** or **Start on right** to match the starting wall as it appears in the image. Use this only with 5 m red rope ends and a consistent filming side. Leave **Auto walls off** when the broadcast reverses sides or the markings differ. The reviewed Nationals edits have a preset orientation.
- To follow a swimmer, pause and select the cap in **Source video**. No wall measurement is required. When ropes are detected, crossing the prior rope pair or jumping to another pair stops tracking. Reconfirm after a cut or ambiguous match.
- **Map lane** suggests an existing usable scale for this frame. **Find pool** checks the paused recording. If the service cannot help, the editor tries an existing scale and then the decoded frame in the browser. Check the wall and red-to-blue transitions. **Track camera** follows pool details in both directions. **Mark by hand** opens the four-point controls. **Apply** with **Fixed camera** unchecked saves a single manual control. A new fixed map replaces the shot's existing maps.
- The automatic detector runs every five frames when indexing new local footage. It checks for at least four aligned red sections, estimates which end faces open water, and requires a run of at least three consistent observations. It rechecks each shot independently. It expects mostly horizontal ropes. It does not identify the swimmer or reconstruct positions beyond the red zone.
- Manual maps have first priority, followed by reviewed four-point controls and automatic wall estimates. The local side marker estimates cover short windows at other distances. When a position leaves the available span, continue with the timing strip. Map other angles by hand. Existing saved imports without automatic observations still support **Find pool**.
- The browser shows the number of agreeing features and the median fitting residual in the working image. For a detector result it shows the number of ropes and the fit of the two transverse edges. These diagnostics describe internal agreement. They cannot establish the true error in metres.

## Local tracker

The local server uses [pyramidal Lucas–Kanade optical flow](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html) on up to 180 features around the mapped region. It checks reverse matches and fits an affine motion with [RANSAC](https://docs.opencv.org/4.x/d1/de0/tutorial_py_feature_homography.html). The initial perspective map still determines distances. The affine fit approximates short changes in viewpoint. Fast perspective changes can invalidate it.

Each run is bounded by marked cuts, time discontinuities, six seconds or 180 frames on each side. A mapped corner may leave a cropped broadcast frame while both marked lane ropes still cross the picture. The off-screen corner is then an estimate from the remaining visible marks, not a new observation. Tracking stops if too little of the lane remains visible, a large scene change occurs, evidence becomes spatially concentrated, or the tracker cannot relock to its initial features for more than eight frames. A local server without the registration endpoint can still use the earlier browser patch matcher. The brief one-corner recovery policy documented in the older notes describes that fallback.

## Results on the local broadcasts

The test set is part of development. These are repeatable checks on these particular camera edits. The results should not be generalized to other pools without testing.

| Race | Previously mapped frames | Additional wall frames | Combined |
| --- | ---: | ---: | ---: |
| Women's 100 m butterfly | 101 | 619 | 720 |
| Men's 100 m freestyle | 79 | 199 | 278 |
| Men's 50 m breaststroke | 99 | 199 | 298 |
| Women's 200 m backstroke | 121 | 902 | 1,023 |
| Women's 400 m medley | 251 | 1,824 | 2,075 |
| **Five-race total** | **651** | **3,743** | **4,394** |

This counts frames with any supported region in the five excerpts (18,161 frames). A specific comparison swimmer may be elsewhere in the pool. In the original 200 m breaststroke race, the combined map count rose from 1,785 to 1,880 of 4,394 frames. With its own four wall times as reference, 1,678 frames could place a line before water masking. A finish-only reference produced 1,319. Continuous full-race projection is still unavailable.

- **Automatic recognition** located seven of ten seed frames. A separate check on ten interior red transitions yielded eight usable automatic estimates, with 0.2–3.2 px perpendicular offsets at 400 × 225. The two freestyle transitions had no automatic map. Manual controls remain available.
- **Tracking after initialization** used the same manually seeded ten 24-interval windows. The new local method followed 238 of 240 intervals, up from 86 for the browser matcher. It processes every frame at up to 640 px on the long edge. The old benchmark sampled every second frame at 800 × 450. This compares the complete methods. The local tracker lost its original features two frames before the end of the window starting at frame 890. The largest discrepancy from the interpolated hand map at the common sample times was 10.24 px at 400 × 225. That measure includes hand-map interpolation error.

The December 25 version 1.0 retest followed 240 of 240 manually seeded intervals. Automatic wall recognition succeeded at seven of ten starting views. The largest sampled disagreement with the hand map increased to 14.31 px at 400 × 225 in the men's freestyle window starting at frame 800. Check that window against stationary pool landmarks before relying on the overlay. The two extra tracked intervals alone do not show an accuracy improvement.

A later December 25 check kept those 240 of 240 short-window maps after allowing a mapped corner to leave a cropped frame. Four of the ten longer 90-frame pans continued after a corner left, adding 9–19 partial maps each. The off-screen corner is an estimate from the remaining visible ropes. This is the same-meet footage, not an independent accuracy test.
- **Longer real run** at frame 1260 of the original recording found the right wall and tracked frames 1134–1439 inclusive. Tracking continued after a mapped corner left the picture near frames 1134 and 1396, with 65 partial maps. It stopped when the original landmarks could not be relocked. Earlier builds stopped at 1156–1395 when a corner left the image.

With the local prepared footage available, run `python scan_pool_views.py` to regenerate the ignored observation files. Run `node tests/vision_coverage.js` and `python tests/vision_windows.py` from the project directory to repeat the checks. The local integration test is `python tests/pool_vision_ui.py`. Set `SWIMMER_TEST_URL` when using an alternate local port.

## Underwater measurements

The original underwater entry shows a short rope-plane guide only. The new correction path applies to calibrated synchronized pairs in **Two-camera joint measurement**. The saved stereo estimates include raw landmarks and calibration. A measured depth requires all of the following.

1. Supply the two calibrated 3 × 4 pinhole projections in a common metric coordinate system. Use camera and housing calibration from the correct medium at the displayed resolution. Never pair different moments of a broadcast.
2. For corrected images continue using the array of matrices. For raw views supply a JSON object with `projection` holding the two matrices and `lenses` holding two entries. Each entry has `model`, `fx`, `fy`, `cx`, `cy`, and `k`. Use [OpenCV fisheye](https://docs.opencv.org/4.x/db/d58/group__calib3d__fisheye.html) with four coefficients in ascending order or [Brown distortion](https://docs.opencv.org/4.x/d9/d0c/group__calib3d.html) with [k1, k2, p1, p2, k3]. Both assume zero skew. Use null for an already rectified view.
3. Include `"medium":"underwater"` and `"waterPlane":[a,b,c,d]` from a survey in that coordinate system. The equation is ax + by + cz + d = 0. Orient the normal into the water. The joint's signed perpendicular distance is reported in metres. Check known depths independently. Lens correction alone cannot model arbitrary flat-port refraction.

The depth path passed synthetic geometry checks. It has no physical validation on the single-view Nationals footage. The smooth 3D preview also detects isolated limb-length spikes when the poses on both sides agree. These preview corrections do not alter raw joints, timing or measurements.
