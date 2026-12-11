# Level 2: Efficiency Optimization Notes

## Method
1. **Baseline first:** I saved the untouched Level 1 controller's metrics before changing anything:
   ```bash
   npm run benchmark -- --scenario baseline,obstacle_barrier,obstacle_pillar_shifted,obstacle_inner_block,efficiency_corridor,soak_test_fault --runs 2 --save-baseline
   ```
   The result is in `candidate/experiments/baseline_metrics.json`. That file is listed in the repo's `.gitignore`, so its numbers are copied below.
2. **One hypothesis at a time:** for each change I re-ran the same command with `--compare-baseline` and kept the change only if all 12 runs still passed with 0 collisions and 0 violations.

## Where the time went (diagnosis)
I broke a baseline-scenario mission down per command, using the `logs/sim_*.json` command logs:
- The four 12 cm vertical moves (descend to part, lift, descend to B, retreat) ran at `speedScale 0.5` and took about 0.75 s each, roughly **3 s of a 6.7 s mission**.
- Every move costs a fixed **0.15 s** overhead (`packages/robot-model/index.js`, `timing.moveCommandOverhead`). The planner always used multi-waypoint routes (lift → cross → lower), even when one joint move was free, and sometimes added a useless 5 mm move.
- `efficiency_corridor` took **16 commands**. The planner tried travel heights in 10 cm steps (0.21, 0.31, 0.41 m):
  - at z 0.31 the carried box clipped the 0.28 m baffle (−4 mm)
  - at z 0.41 the forearm passed 8 mm under the overhead duct, inside my 10 mm margin

  So it fell back to a long 5-move outer arc and missed the mid-height corridor.

## Hypotheses and results (averages over 6 scenarios × 2 seeds, start seed 100)

| Step | Change | avg simTime | avg joint (rad) | avg path (m) | avg cmds | pass / collisions |
|---|---|---|---|---|---|---|
| Baseline (Level 1) | none | **8.4299 s** | 10.938 | 2.3488 | 12.67 | 12/12, 0 |
| A | vertical approach moves at `speedScale 1.0` (was 0.5) | 7.6802 s (−8.9%) | 10.938 | 2.3488 | 12.67 | 12/12, 0 |
| A+B | also try **one direct joint move** first (still swept-checked) | 7.1700 s (−15.0%) | 10.008 | 2.2052 | 11.83 | 12/12, 0 |
| A+B+C | also try travel heights every **5 cm** (was 10 cm) | 7.0577 s (−16.3%) | 9.896 (−9.5%) | 2.2311 (−5.0%) | 11.5 (−9.2%) | 12/12, 0 |
| +D | travel heights start from the **lower** end of the leg (arm may drop first) | see E | | | | 12/12, 0 |
| +E | check **all** candidate routes and run the **fastest** (simulator's own timing formula) | **6.8753 s (−18.4%)** | **9.801 (−10.4%)** | **2.2115 (−5.9%)** | **11.17 (−11.8%)** | 12/12, 0 |
| +F | if the exact grasp/release pose collides, use the nearest free point inside the allowed tolerances | no change (centre is free in all public scenarios) | | | | 12/12, 0 |

Why D and E go together: D made `efficiency_corridor` faster (8.30 → 7.23 s) but `obstacle_pillar_shifted` slower (7.79 → 8.19 s), because the planner still took the *first* working route in a fixed order. E removes that ordering problem: every collision-free candidate is timed, and the quickest one wins.

### Per scenario: baseline → final
| Scenario | simTime (s) | joint (rad) | commands |
|---|---|---|---|
| baseline | 6.6956 → 5.0651 | 8.655 → 7.224 | 10 → 8 |
| obstacle_barrier | 7.9125 → 6.5032 | 11.277 → 9.797 | 11 → 10 |
| obstacle_pillar_shifted | 8.4742 → 7.7920 | 12.082 → 12.083 | 13 → 13 |
| obstacle_inner_block | 7.7627 → 6.3199 | 10.063 → 8.723 | 11 → 10 |
| efficiency_corridor | 9.6515 → 7.2323 | 10.804 → 9.711 | 16 → 12 |
| soak_test_fault | 10.0831 → 8.3390 | 12.746 → 11.267 | 15 → 14 |

`efficiency_corridor` now carries the part straight through the corridor between the baffle and the duct, with the full 10 mm margin.

## Robustness check: does the faster code still pass everything?
I compared the committed Level 1 controller (old) with this one (new), running both on identical inputs:
- **Seed sweep:** all 6 public scenarios plus `custom_twin_columns`, 44 seeds each (1–40, 42, 77, 100, 101). That's 308 runs per controller.
  - Old: 308/308 pass. New: **308/308 pass**.
  - New is faster on every scenario: 8–25%.
  - 0 collisions or violations; worst placement error 0.69 mm.
- **Unseen random layouts:** 300 generated layouts. They have shifted stations, rotated parts, walls, tall pillars, inner racks, baffle + duct corridors, twin columns and wall + pillar, with noise and slip in half of them. Impossible layouts (arm colliding at home, obstacle on a station) were rejected first.
  - Results:

    | Layout type | n | old pass | new pass | time gain (where both pass) |
    |---|---|---|---|---|
    | none | 49 | 46 | 49 | 23.9% |
    | wall | 42 | 42 | 42 | 18.8% |
    | pillar | 43 | 40 | 42 | 13.5% |
    | inner_rack | 35 | 19 | 27 | 18.1% |
    | corridor | 24 | 23 | 24 | 14.1% |
    | twin | 50 | 46 | 50 | 16.4% |
    | wall_plus_pillar | 57 | 57 | 57 | 17.0% |
    | **Total** | **300** | **273 (91.0%)** | **291 (97.0%)** | |

  - **0 regressions:** no layout where the old code passed and the new code fails.
  - **18 layouts the old code failed now pass.**
  - **0 collisions or violations** in any run; at most 0.9 s of real time per mission.
  - **Of the 9 remaining failures, 8 are physically impossible.** For the exact grasp or release pose, and for every point inside the allowed tolerance, every IK solution puts the upper arm inside a rack. No controller could solve them.
  - **On solvable layouts the pass rate is 291/292 (99.7%).** The one miss (rand_176) is a thin pillar right beside the carry path, where every candidate route touches it. That is a known limitation of the one-detour route family.
  - The test scripts are not part of the submission. They ran both controllers in-process with `SimulationEngine` + `createRobotTools`, exactly like `diagnostic_demo.js`.

### Bugs and gaps this testing found (and fixed)
- **D:** travel heights only went *up* from the start, so a far-out part (radius 0.70 m) was unreachable from the high home pose.
- **E:** the "first route wins" order made one scenario slower after D.
- **F:** in 6 layouts the exact centre pose was blocked by a rack, but a point a few mm away (still inside the grasp or release tolerance) was free.
- **Grid bug in F:** my first version of the search grid stepped −28, −23, …, −3, +2 mm and never landed exactly on 0. So it grasped 2–3 mm off-centre even when the centre was free (inner block 6.32 → 7.04 s). Fixed by building the grid outward from zero; times went back to 6.32 s.

## Trade-offs accepted
- **Faster approach (A):** in the simulator, speed has no effect on collision checks or the grasp, so this costs no safety here. On real hardware, slowing down near contact protects against sensor error and impact; I would re-introduce a slower final few centimetres there.
- **Direct joint moves (B):** the TCP path is a curve in joint space, not a straight line, so it is less predictable to watch. It is still swept-checked for every link and the carried box, with the same 10 mm margin.
- **Clearances got tighter, not unsafe:** routes now run closer to obstacles (e.g. 10–11 mm under the duct in `efficiency_corridor`), but never below the 10 mm planning margin when a margin route exists. The exact-check fallback (margin 0) is only used when no route has 10 mm of room (e.g. leaving home in `custom_twin_columns`).
- **More planning work (C, E):** the planner now checks and times every candidate route. That costs no simulated time, only real CPU time: up to about 1 s per mission on the hardest random layouts, against a 15 s limit.
- **Off-centre grasp/release (F):** this only happens when the exact pose collides. The grasp stays at least 4 mm inside the 32 mm zone after allowing for the sensor-noise bound. The release shift is at most 15 mm, so the placement error stays under the 25 mm tolerance.
- **Not changed:** `speedScale` never exceeds 1.0, collision checking is not weakened, pick and place are not skipped, and no waypoints are hard-coded.

## Verify
```bash
npm run benchmark -- --scenario baseline,obstacle_barrier,obstacle_pillar_shifted,obstacle_inner_block,efficiency_corridor,soak_test_fault --runs 2 --compare-baseline
npm run validate -- --level 2
```
