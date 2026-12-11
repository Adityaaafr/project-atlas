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
For each travel leg, the controller lists candidate routes from simplest to most complex and uses the first one whose segments are all collision-free:

1. **Straight across** at the hover height.
2. **Straight across, higher up**: every 10 cm, plus just above each obstacle's top.
3. **Arc around the robot base** at a radius just inside or just outside each obstacle, at those same heights.

Routes are first planned with 10 mm of spare clearance. If none exists, the controller accepts a route that passes the simulator's exact check, which still means zero collisions. IK is always seeded with the previous joints, so the arm does not flip to another branch mid-path.

## Faults and sensor noise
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
| `travelTo` | Try candidate routes and execute the first collision-free one |
| `candidateRoutes`, `travelHeights`, `detourRadii`, `arcPoints` | Build the list of routes to try |
| `planPath` | IK for every waypoint plus a swept collision check for every segment |
| `safeMove` | Collision-checked short vertical move |

## How to run
```bash
npm run sim -- --scenario baseline --seed 42      # one scenario
npm run validate -- --level 1                     # official Level 1 check
npm run dev                                       # 3D viewer at http://localhost:5173
```

## Results (seed 42 unless noted)
| Scenario | Result | Route to Station B | Collisions |
|---|---|---|---|
| baseline | PASS | straight, z 0.21 | 0 |
| obstacle_barrier | PASS | straight over the wall, z 0.51 | 0 |
| obstacle_pillar_shifted | PASS | arc inside the pillar, r 0.37 | 0 |
| obstacle_inner_block | PASS | straight over the guard, z 0.40 | 0 |
| soak_test_fault (seed 77) | PASS | slip on attempt 1, grasped on attempt 2; over the wall | 0 |
| custom_twin_columns | PASS | arc through the gap, r 0.51, z 0.51 | 0 |

Running any scenario twice with the same seed gives identical metrics.

The Python starter `mission_controller.py` is not used.
