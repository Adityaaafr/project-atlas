# Experiments

| File | What it is |
|---|---|
| `diagnostic_demo.js` / `diagnostic_demo.py` | Provided one-move API examples (`npm run diagnostic`) |
| `custom_twin_columns.json` | **My custom Level 1 scenario**: two columns with a narrow gap, shifted stations, a rotated part, sensor noise and a gripper slip |
| `custom_twin_columns.md` | Layout, how to run it, results, and what it exposed in the controller |

## Run the custom scenario
```bash
npm run sim -- --scenario custom_twin_columns --seed 42
```
The simulator finds the scenario by its `id`, because it scans this folder too. It passes on seeds 42, 7, 77 and 123 with 0 collisions.
