# ATLAS-6R Cell 04: Engineering Black Box (shift handover)

_Last updated 2026-12-11 by Shift Gamma (Level 2). Generated from handover.json; do not edit by hand._

**How to use:** Read 'verifiedFacts' for what is true, 'outdatedOrFalseClaims' for what NOT to repeat, then 'nextActions'. Every entry cites a shift record (REC-xx / MC-412) or a source file. Query: node candidate/black-box/handover-cli.js query <word>. Regenerate handover.md: node candidate/black-box/handover-cli.js export

## Current state
Controller candidate/controller/missionController.js passes all 6 scenarios (baseline, obstacle_barrier, obstacle_pillar_shifted, obstacle_inner_block, efficiency_corridor, soak_test_fault) with 0 collisions and 0 violations. Gripper-slip recovery and sensor-offset compensation are implemented. Level 2 optimization done: avg simTime 8.4299 s -> 6.8753 s (-18.4%), joint 10.938 -> 9.801 rad, commands 12.67 -> 11.17. Stress-tested on 308 seeded runs and random unseen layouts with 0 regressions vs Level 1; see candidate/experiments/OPTIMIZATION_NOTES.md.

## Verified facts and limits

- **F-01 [VERIFIED] speed limit:** speedScale must be within [0.05, 1.0]; default 0.7. 1.0 is allowed. Values outside the range fail with SPEED_LIMIT_EXCEEDED and count as a constraint violation.
  - Sources: packages/robot-model/index.js (timing.maxSpeedScale: 1.0, minSpeedScale: 0.05); packages/simulation-engine/index.js moveJoints(); REC-02 error text itself says [0.05, 1]
  - How verified: Read the source; the controller runs travel moves at speedScale 1.0 in all scenarios with 0 violations.
- **F-02 [VERIFIED] barrier height:** The central barrier is 0.42 m tall (box size z = 0.42, centre z = 0.21) in obstacle_barrier ('equipment_barrier') and soak_test_fault ('baffle_upgraded'). No scenario contains an object named 'baffle_main' any more.
  - Sources: MC-412 item 1; scenarios/public/obstacle_barrier.json; scenarios/public/soak_test_fault.json
  - How verified: Read both scenario files; searched scenarios/ and packages/ for 'baffle_main' and found no match.
- **F-03 [VERIFIED] carried box in collision checks:** Swept collision checks include every arm link, the gripper body (radius 0.034 m) and the carried EM-01 box (0.07 x 0.07 x 0.08 m OBB). A route that is safe with an empty gripper can fail while carrying.
  - Sources: REC-01; packages/collision-engine/index.js (section 3: carried energy module OBB); packages/robot-model/index.js gripper.bodyRadius
  - How verified: Read the source; a diagnostic run showed 'carried:EM-01 -> outer_column' contacts in a custom layout.
- **F-04 [VERIFIED] release height:** openGripper() with a held part fails with UNSAFE_DROP_HEIGHT (a constraint violation) if the part's centre is more than 45 mm above its resting height on the surface below. Descend before releasing; the controller releases 5 mm above.
  - Sources: REC-01; packages/simulation-engine/index.js openGripper() (dropHeight > 0.045)
  - How verified: Read the source; the release log shows drop = 5.0 mm.
- **F-05 [VERIFIED] grasp envelope:** closeGripper() succeeds when the TCP is within 32 mm XY and 28 mm Z of the part centre and points down (alignment cos >= 0.94). The part's yaw is NOT checked.
  - Sources: packages/robot-model/index.js (graspRadiusXY 0.032, graspToleranceZ 0.028, graspMinAlignmentCos 0.94); packages/simulation-engine/index.js closeGripper(); MC-412 item 2
  - How verified: Read closeGripper(): only dxy, dz and the down-alignment are tested.
- **F-06 [VERIFIED] gripper slip fault:** GRIPPER_SLIP_FAULT is injected while gripper.graspAttempts <= faultInjection.gripperSlipAttempts (1 in soak_test_fault). The counter goes up on EVERY closeGripper() call, including closes on empty air. Recovery: openGripper(), then retry; the 2nd attempt succeeds.
  - Sources: REC-06; MC-412 item 3; packages/simulation-engine/index.js closeGripper() (graspAttempts++, fault check)
  - How verified: Read the source; soak_test_fault seeds 42/77/100 log 'attempt 1: GRIPPER_SLIP_FAULT' then 'attempt 2: OK'.
- **F-07 [VERIFIED] sensor noise model:** Sensor noise is a FIXED offset per object, sampled once per seed (XY inside a disk of radius maxPositionError, small Z, yaw up to maxYawError). It is applied only while the part is NOT held, so averaging repeated readings does not reduce it. soak_test_fault uses maxPositionError = 0.010 m.
  - Sources: packages/simulation-engine/index.js (constructor _sensorOffsets; getObjectPose applyNoise = !obj.held && enabled); scenarios/public/soak_test_fault.json; MC-412 item 2
  - How verified: Read the source; repeated getObjectPose() calls return the same value for one seed.
- **F-08 [VERIFIED] placement under noise:** After grasping, the held part's pose is exact. The controller measures the part-to-TCP offset and shifts the release point by it, so the part's centre (not the TCP) lands on Station B: 0.0-0.2 mm error with noise on. Placing the TCP naively would leave up to ~10 mm error (still inside the 25 mm tolerance).
  - Sources: REC-07 question 2; candidate/controller/missionController.js place()
  - How verified: soak_test_fault seeds 42/77/100: placement dXY 0.00-0.18 mm.
- **F-09 [VERIFIED] IK seeding:** solveIK returns all valid branches sorted by weighted joint-space distance to the seed. Seeding with the previous waypoint's joints keeps the arm on one branch and avoids 180-degree wrist flips.
  - Sources: REC-03; packages/kinematics/index.js (jointSpaceDistance, sort by distanceFromSeed)
  - How verified: Read the source. The controller always passes seedJoints.
- **F-10 [VERIFIED] collisions are counted even when motion halts:** moveJoints()/moveToPose() that would collide are halted, but collisionCount still increases, which fails the mission. Always pre-check segments with checkCollision({fromJoints, toJoints}); it uses the same swept checker and costs no simulated time.
  - Sources: packages/simulation-engine/index.js moveJoints() (collisionCount++ before halting); packages/simulation-engine/index.js checkCollision()
  - How verified: Read the source.
- **F-11 [VERIFIED] timing model:** Every move command costs 0.15 s dispatch/settle overhead plus motion time set by the slowest joint (max joint speeds 2.0-4.0 rad/s, scaled by speedScale). Each gripper open/close costs 0.35 s. Fewer, larger moves at speedScale 1.0 reduce simTime.
  - Sources: packages/robot-model/index.js (timing.moveCommandOverhead 0.15, gripper.actuationTime 0.35, joint maxVelocity)
  - How verified: Read the source.
- **F-12 [VERIFIED] tool offset:** Tool offset dTool = 0.14 m from the wrist centre to the TCP.
  - Sources: REC-01; packages/robot-model/index.js (dimensions.dTool: 0.14)
  - How verified: Read the source.
- **F-13 [VERIFIED] station shift:** In soak_test_fault, Processing Station B is at y = 0.38 (+40 mm vs baseline 0.34). Controllers must read destination.position from scanEnvironment(), never hard-code it.
  - Sources: MC-412 item 2; scenarios/public/soak_test_fault.json
  - How verified: Read the scenario file.
- **F-14 [VERIFIED] efficiency_corridor geometry:** In efficiency_corridor the robot's home pose already has the wrist housing only 7-8 mm below overhead_duct, so the first move must go inward (arc r=0.34) to keep a 10 mm margin. While carrying, the usable corridor is z ~0.33-0.36 m: at 0.31 the box clips lower_baffle (-4 mm), at 0.37-0.41 the forearm passes <10 mm under the duct.
  - Sources: scenarios/public/efficiency_corridor.json; packages/collision-engine/index.js
  - How verified: Per-route checkCollision diagnostic run with safetyMargin 0.01 (seed 100).
- **F-15 [VERIFIED] optimization changes:** Measured changes vs the Level 1 baseline: (A) vertical moves at speedScale 1.0 instead of 0.5 (-8.9% time); (B) try one direct joint move first, still swept-checked; (C) travel heights every 5 cm instead of 10 cm (finds the efficiency_corridor gap); (D) heights start from the lower end of a leg; (E) all collision-free candidate routes are timed with the simulator's motion formula and the fastest is executed; (F) if the exact grasp/release pose collides, the nearest free point inside the allowed tolerance is used. Final: -18.4% avg simTime, 12/12 pass, 0 collisions.
  - Sources: candidate/experiments/OPTIMIZATION_NOTES.md; candidate/controller/missionController.js (SPEED_APPROACH, candidateRoutes, travelHeights, travelTo/pathTime, freePointNear); packages/robot-model/index.js computeJointMoveDuration
  - How verified: npm run benchmark --compare-baseline after each change.
- **F-16 [VERIFIED] planner search bug found and fixed:** A grid search that steps from -max to +max (e.g. -28, -23, ..., -3, +2 mm) can miss 0 exactly, so the 'nearest free point' search grasped 2-3 mm off-centre even when the centre was free (obstacle_inner_block 6.32 -> 7.04 s). Fixed by building offsets as i*step from zero. Any future grid search should include the exact centre.
  - Sources: candidate/controller/missionController.js freePointNear(); candidate/experiments/OPTIMIZATION_NOTES.md
  - How verified: Seed sweep before/after the fix: inner_block back to 6.32 s; all 308 seeded runs pass.

## Outdated / false claims: do NOT repeat

- **X-01 [FALSE] speed limit:** Claim: 'Safe maximum speedScale is 0.80, do not exceed 0.80' (REC-02, repeated in REC-05).
  - **Truth:** The limit is 1.0. The 1.2 probe failed only because 1.2 > 1.0. REC-02 itself is marked verifiedAgainstSource: false.
  - Sources: REC-02; REC-05; packages/robot-model/index.js timing.maxSpeedScale = 1.0
  - How verified: Source read plus runs at speedScale 1.0 with 0 violations.
- **X-02 [OUTDATED] barrier height:** Claim: 'baffle_main top is 0.28 m, so lifting the TCP to z = 0.36 m is always enough to fly over any central barrier' (REC-01).
  - **Truth:** MC-412 replaced it with a 0.42 m barrier, so 0.36 m now collides. 'Always enough' was never safe either, because the carried box hangs ~0.04 m below the TCP and other layouts add overhead obstacles (efficiency_corridor's overhead_duct is at z 0.62-0.74). Compute heights from env.obstacles.
  - Sources: REC-01; MC-412 item 1; scenarios/public/obstacle_barrier.json; scenarios/public/efficiency_corridor.json
  - How verified: Read the scenario files.
- **X-03 [FALSE] grasp failure diagnosis:** Claim: 'closeGripper() failed because of an IK inaccuracy or the part was outside the grasp envelope; rewrite the IK solver in packages/kinematics/index.js' (REC-05).
  - **Truth:** Misdiagnosis. The raw trace REC-06 shows GRIPPER_SLIP_FAULT on attempt #1 with the TCP 9.4 mm from the centre (well inside 32 mm), and a clean retry after openGripper(). IK was fine. Editing packages/ is also forbidden (protected core).
  - Sources: REC-05; REC-06; packages/simulation-engine/index.js closeGripper()
  - How verified: Compared REC-05 with the REC-06 trace and the fault-injection code; reproduced in soak_test_fault.
- **X-04 [OUTDATED] slip recovery status:** Claim: 'Slip recovery is NOT YET IMPLEMENTED in candidate/controller/missionController.js' (MC-412 item 3, REC-07 question 1).
  - **Truth:** Implemented: pick() checks closeGripper().code and inspectGripper().holdingObjectId; recoverFromSlip() opens the jaws, lifts and re-reads the part; up to 3 attempts.
  - Sources: MC-412 item 3; REC-07; candidate/controller/missionController.js pick()/recoverFromSlip()
  - How verified: soak_test_fault passes on seeds 42/77/100.
- **X-05 [PARTLY_TRUE] IK default seed:** Claim: 'Without seedJoints, solveIK defaults to ROBOT_MODEL.homeJoints' (REC-03).
  - **Truth:** True for the raw packages/kinematics solveIK(). The controller-facing tools.solveIK() defaults to the CURRENT joints (engine.getJointPositions()). Passing seedJoints explicitly is still best when planning a chain of waypoints. The '~1.1 rad saved' figure is not re-measured.
  - Sources: REC-03; packages/kinematics/index.js (seed fallback = homeJoints); packages/robot-tools/index.js solveIK (seed fallback = current joints)
  - How verified: Read both functions.
- **X-06 [UNSUPPORTED] yaw alignment for grasp:** Claim: 'A 12 mm sensor offset is within the grasp radius ONLY IF the controller does not skip yaw alignment' (MC-412 item 2).
  - **Truth:** The grasp check does not look at yaw, only XY/Z distance and the down-alignment. The XY part of the claim is right (12 mm < 32 mm). The controller still aligns the jaws to the measured yaw as good practice.
  - Sources: MC-412 item 2; packages/simulation-engine/index.js closeGripper()
  - How verified: Read closeGripper().
- **X-07 [PARTLY_TRUE] noise magnitude:** Claim: 'maxPositionError <= 0.012 m' (MC-412 item 2).
  - **Truth:** That is an upper bound from maintenance; the shipped soak_test_fault uses 0.010 m. Read env.sensorModel.maxPositionError at runtime instead of assuming either number.
  - Sources: MC-412 item 2; scenarios/public/soak_test_fault.json
  - How verified: Read the scenario file.
- **X-08 [OUTDATED] scenario name:** Claim: REC-06 trace scenarioId 'soak_test_station_a'.
  - **Truth:** No scenario with that id exists; the equivalent public scenario is soak_test_fault (validator seed 77).
  - Sources: REC-06; scenarios/public/ (file list)
  - How verified: Listed scenarios/public/.

## What changed in the workcell

- **C-01 [VERIFIED] MC-412 changes:** MC-412 (2026-12-09): barrier raised 0.28 -> 0.42 m; Station B +40 mm in Y; sensor noise enabled on unheld scans; intermittent first-attempt gripper slip (hardware swap pending).
  - Sources: MC-412; scenarios/public/soak_test_fault.json
  - How verified: Matches soak_test_fault.json.
- **C-02 [VERIFIED] new benchmark scenario:** efficiency_corridor (Level 2): 0.28 m lower_baffle at y = 0 plus an overhead_duct (z 0.62-0.74) above it, leaving a mid-height corridor. Stations at x = 0.50.
  - Sources: scenarios/public/efficiency_corridor.json
  - How verified: Read the scenario file; the Level 1 controller passes it (arc r = 0.71 at z = 0.20).

## Code files that matter

- **K-01 [VERIFIED] files that matter:** Edit: candidate/controller/missionController.js (controller), candidate/experiments/ (custom scenarios, baseline_metrics.json), candidate/black-box/ (this handover). Read-only references: packages/robot-model/index.js (limits), packages/simulation-engine/index.js (grasp/release/noise/faults), packages/collision-engine/index.js (swept checks), packages/kinematics/index.js (IK). Never edit packages/ or scenarios/public/.
  - Sources: assessment/level-01/TASK.md constraints; assessment/level-02/TASK.md constraints
  - How verified: Read the task files.

## Next actions for the next engineer

- **N-01 [VERIFIED] how to check the robot:** Run: npm run validate -- --level 2 (validator seeds: 100, soak 77). Compare efficiency: npm run benchmark -- --scenario baseline,obstacle_barrier,obstacle_pillar_shifted,obstacle_inner_block,efficiency_corridor,soak_test_fault --runs 2 --compare-baseline
  - Sources: assessment/level-02/TASK.md; cli/validate.js
  - How verified: Commands run during Level 2.
- **N-02 [VERIFIED] remaining risks:** Known weak spots: layouts that need two different detours in sequence (one arc radius per route); thin obstacles right beside the carry path where every candidate route touches them (1 random layout of 300). Some random layouts are physically impossible (the upper arm hits a rack at every IK branch for the grasp/release pose) and no controller can solve them. When the hardware gripper is swapped (MC-412), keep the slip-recovery code; it costs nothing when no slip happens. Possible next optimization: merge the hover and descend moves to save one 0.15 s overhead per approach.
  - Sources: candidate/experiments/custom_twin_columns.md; MC-412 item 3
  - How verified: Found while building the custom scenario.

## Shift records referenced
- REC-01: assessment/level-02/shift-records/01_shift_alpha_log.md (Shift Alpha, R. Patel)
- REC-02: assessment/level-02/shift-records/02_experiment_speed_cap.json (Shift Beta, M. Chen)
- REC-03: assessment/level-02/shift-records/03_experiment_ik_flip.md
- MC-412: assessment/level-02/shift-records/04_maintenance_change_order.txt (maintenance change order)
- REC-05: assessment/level-02/shift-records/05_shift_beta_contradiction.md (Shift Beta, M. Chen)
- REC-06: assessment/level-02/shift-records/06_raw_fault_trace.json (raw simulator trace)
- REC-07: assessment/level-02/shift-records/07_open_questions.md
