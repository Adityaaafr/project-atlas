# Custom scenario: `custom_twin_columns`

File: `candidate/experiments/custom_twin_columns.json`

## Layout
- Two columns stand between the stations, with a narrow gap between them:
  - **Inner column:** a 0.10 × 0.10 × 0.60 m box at `[0.30, -0.02]`. It is kept below 0.60 m because at the home pose the robot's forearm runs at z≈0.74 above x≈0.3; a taller column puts the robot *inside* it before it moves (checked with `checkCollision` on the home joints).
  - **Outer column:** a 0.90 m tall cylinder (r = 0.07) at `[0.68, 0.00]`. It is too tall to fly over.
- Both stations are shifted to different distances from the base: A at `[0.42, -0.36]`, B at `[0.52, 0.30]`.
- The module is rotated (yaw −0.6 rad).
- Sensor noise (±10 mm) and a first-attempt gripper slip are both switched on.

## How to run
```bash
npm run sim -- --scenario custom_twin_columns --seed 42
```
The simulator finds the scenario by its `id`, because it also scans `candidate/experiments/`. You can also pass the path: `--scenario candidate/experiments/custom_twin_columns.json`.

## Result
PASS on seeds 42, 7, 77 and 123, with 0 collisions and 0 violations. Two runs on the same seed give identical metrics.

The chosen carry route is `arc r=0.51 at z=0.51`: through the gap, high enough that the arm clears the inner column and low enough that the carried box stays on the near side of the outer column.

## What it exposed (and what was changed)
1. **Leaving home failed:** at home the gripper is only 8 mm from the inner column, so a 10 mm planning margin rejected every route. Fix: plan with 10 mm first, then fall back to the simulator's exact check (still zero collisions).
2. **Carry failed:** below z≈0.40 the upper arm or forearm hits the inner column, and at z≈0.50–0.60 a *straight* move swings the box into the outer column. The planner only tried two heights. Fix: also try travel heights every 10 cm, so an arc between the columns at mid height is found.
