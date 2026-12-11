# Level 1 Mission Controller (JavaScript)

**File:** `missionController.js`. Mode is `js-module`, set in `candidate/atlas.config.json`.

It picks Energy Module `EM-01` from Source Station A and places it on Processing Station B. Every position comes from `scanEnvironment()` and `getObjectPose()`. No scenario coordinates, waypoints or scenario names are hard-coded.

## Mission sequence
1. Hover above the part.
2. Descend.
3. Close the gripper. Check `closeGripper()` and `inspectGripper()`.
4. Lift.
5. Travel to above Station B.
6. Descend.
7. Release (`openGripper()`).
8. Retreat upwards.

Every move is tested with `checkCollision({ fromJoints, toJoints })` **before** it is executed. That swept check covers every arm link, the gripper and the carried box.

## How travel routes are chosen
For each travel leg, the controller builds a list of candidate routes and keeps every one whose segments are all collision-free. It then runs the **fastest** of them, timed with the same formula the simulator uses (0.15 s per move plus each joint's accelerate/cruise/decelerate time):

0. **One direct joint move** to the goal (fewest commands).
1. **Straight across** at a travel height. Heights are tried every 5 cm, starting from the lower end of the leg, plus just above each obstacle's top.
2. **Arc around the robot base** at a radius just inside or just outside each obstacle, at those same heights.

Routes are first planned with 10 mm of spare clearance. If none exists, the controller accepts a route that passes the simulator's exact check, which still means zero collisions. IK is always seeded with the previous joints, so the arm does not flip to another branch mid-path.

## Blocked grasp or release pose
If the arm cannot be at the exact grasp centre (or release point) without hitting something, `freePointNear()` searches a 5 mm grid, nearest first, for a collision-free point that still meets the rules:
- **Grasp:** within the 32 mm grasp zone, minus the sensor-noise bound and 4 mm spare.
- **Release:** at most 15 mm sideways and 30 mm higher.

In all public scenarios the exact centre is free, so nothing changes there.

## Faults and sensor noise
- **Speed:** travel and vertical moves both use `speedScale 1.0`, the allowed maximum. The vertical moves used 0.5 in Level 1.
- **Gripper slip (`GRIPPER_SLIP_FAULT`):** open the gripper, lift, re-read the part pose and retry, up to 3 attempts.
- **Sensor noise (±10 mm):**
  - The noise is a fixed offset per object for each seed, and it only applies while the part is not held.
  - ±10 mm is inside the 32 mm grasp radius, so grasping at the measured centre works.
  - Once the part is held, its true position is known. The release point is shifted by the measured part-to-gripper offset, so the part's centre lands on Station B.

## Main functions
| Function | Purpose |
|---|---|
| `runMission` | Entry point: pick with retries, then place |
| `pick` / `place` | The pick and place sequences |
| `recoverFromSlip` | Open the gripper and lift clear after a failed grasp |
| `travelTo` | Check all candidate routes and execute the fastest collision-free one |
| `pathTime`, `moveDuration` | Estimate a route's time with the simulator's motion formula |
| `freePointNear`, `poseIsFree` | Find the nearest collision-free grasp or release point |
| `candidateRoutes`, `travelHeights`, `detourRadii`, `arcPoints` | Build the list of routes to try |
| `planPath` | IK for every waypoint plus a swept collision check for every segment |
| `safeMove` | Collision-checked short vertical move |

## How to run
```bash
npm run sim -- --scenario baseline --seed 42      # one scenario
npm run validate -- --level 1                     # official Level 1 check
npm run dev                                       # 3D viewer at http://localhost:5173
```

## Results (after Level 2 optimization, seed 100)
| Scenario | Result | Route to Station B | Collisions |
|---|---|---|---|
| baseline | PASS | direct joint move | 0 |
| obstacle_barrier | PASS | straight over the wall, z 0.50 | 0 |
| obstacle_pillar_shifted | PASS | arc inside the pillar, r 0.37 | 0 |
| obstacle_inner_block | PASS | straight over the guard, z 0.40 | 0 |
| efficiency_corridor | PASS | straight through the corridor, z 0.35 | 0 |
| soak_test_fault | PASS | slip on attempt 1, grasped on attempt 2; over the wall | 0 |
| custom_twin_columns | PASS | arc through the gap, r 0.51, z 0.50 | 0 |

Level 2 made it 18.4% faster on average. It was also stress-tested on hundreds of seeds and random layouts. See `candidate/experiments/OPTIMIZATION_NOTES.md`.

Running any scenario twice with the same seed gives identical metrics.

The Python starter `mission_controller.py` is not used.
