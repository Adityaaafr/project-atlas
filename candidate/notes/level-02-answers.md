# Level 2 — Engineering Answers

1. Black Box Design

One of the important things I wanted to address during this project was the problem of losing technical knowledge between different AI conversations or development sessions.

To solve this, I implemented a system called the Black Box, which acts as a persistent knowledge store for the project.

The main source of truth is `candidate/black-box/handover.json`. I committed this file to Git so that the stored information remains available even after restarting the environment or switching to a new AI conversation.

Each entry in this file contains a unique ID, a category, a status, the relevant claim or statement, its supporting references, and an explanation of how I verified it.

I divided the information into five categories: `verifiedFacts`, `outdatedOrFalseClaims`, `workcellChanges`, `keyFiles`, and `nextActions`.

I also introduced different status values, such as `VERIFIED`, `OUTDATED`, `FALSE`, `PARTLY_TRUE`, and `UNSUPPORTED`. This helps distinguish between information that is confirmed, information that has changed, and assumptions that don't have sufficient evidence.

For managing this information, I implemented `store.js`, which handles reading, searching, and adding entries. It can also generate a Markdown handover document. I made it usable in both the Node.js environment and the browser dashboard, where it can be accessed through the Check Black Box Store button.

I also created `handover-cli.js` to make the system easier to operate from the command line. It supports commands such as `summary`, `query`, `list`, `add`, and `export`. The export command regenerates the Markdown handover from the JSON data.

The generated `handover.md` provides a human-readable version of the stored knowledge. I can share this document with another developer or provide it to a fresh AI conversation so that the work can continue without depending on the previous conversation history.

I chose JSON as the primary format because it is easy for both programs and AI systems to understand and process. The status field helps prevent outdated information from being treated as correct, while the references make it possible to trace individual claims back to their original evidence.

Overall, the purpose of the Black Box is to make project knowledge persistent, structured, and verifiable rather than relying entirely on conversational memory.

2. Contradictions I Identified

During the investigation, I came across several cases where earlier explanations or assumptions did not match the actual implementation. I checked these against the source code, recorded evidence, and simulation results.

First contradiction: Maximum speed scale

There was an earlier claim that the maximum permitted `speedScale` was 0.80. After inspecting `packages/robot-model/index.js`, I found that the actual value is:

`maxSpeedScale: 1.0`

The earlier test using 1.2 failed because it exceeded the permitted maximum of 1.0, not because the system was restricted to 0.80. The error message in REC-02 also explicitly showed the valid range as `[0.05, 1]`.

I then verified that the controller could operate at a speed scale of 1.0 without any violations.

Therefore, I marked the original 0.80 claim as FALSE.

Second contradiction: Incorrect diagnosis of the gripper failure

Another earlier assumption was that `closeGripper()` was failing because of an inverse kinematics problem and that the IK solver needed to be rewritten.

However, when I examined the actual execution trace in REC-06, I found something different.

The first grasping attempt encountered a `GRIPPER_SLIP_FAULT`, even though the horizontal distance between the gripper and the object was only 9.4 mm, which is within the permitted 32 mm grasp radius. The retry then succeeded.

After investigating `closeGripper()` in `packages/simulation-engine/index.js`, I found that the simulator deliberately injects a gripper-slip fault while the grasp-attempt count is within the configured fault limit.

This showed that the problem was related to the simulator's fault-injection mechanism rather than inverse kinematics.

Consequently, rewriting the IK solver would have been unnecessary. I also confirmed that files inside the `packages/` directory must not be modified.

Another important correction: Barrier height

There was also an outdated assumption that the barrier was 0.28 m high and that travelling at z = 0.36 m would always be sufficient to clear it.

However, the later update MC-412 increased the barrier height to 0.42 m. I checked the scenario files and confirmed the updated value. I also found that the older `baffle_main` object no longer appears in any scenario.

I therefore classified the earlier information as OUTDATED.

Apart from these major contradictions, I identified two smaller inaccuracies. The statement that `solveIK` defaults to `homeJoints` is only true for the raw kinematics function; `tools.solveIK` uses the current joint configuration by default. I also found no evidence that yaw alignment is required for grasping, because `closeGripper()` does not perform a yaw check.

These investigations helped me distinguish actual engineering problems from incorrect assumptions before making unnecessary changes to the implementation.

3. Optimization Hypothesis and Results

After understanding the existing implementation, I focused on improving the robot's simulation performance without compromising collision safety.

I first examined where the robot was spending most of its time and identified three main bottlenecks.

The first was vertical movement. The robot performed four vertical movements at a `speedScale` of 0.5, which together consumed approximately three seconds of a mission that originally took around 6.7 seconds.

The second issue was movement overhead. Every movement introduced approximately 0.15 seconds of additional overhead, and the existing planner frequently divided routes into several smaller movements.

The third issue appeared in the `efficiency_corridor` scenario. The planner checked possible travel heights in increments of 10 cm, which caused it to miss a narrow corridor at an intermediate height. As a result, the robot needed a route involving 16 commands.

Based on these observations, I developed and tested three optimizations separately using the `--compare-baseline` option.

Optimization A — Increase vertical movement speed

I increased the speed scale for vertical movements from 0.5 to 1.0.

This reduced the average simulation time from approximately 8.43 seconds to 7.68 seconds.

Optimization B — Attempt direct joint movement

Next, I modified the route execution strategy to attempt a single direct joint movement before splitting the route into smaller movements.

Importantly, this movement was still checked using swept collision detection before execution.

This reduced the average simulation time further to approximately 7.17 seconds.

Optimization C — Improve travel height resolution

Finally, I changed the travel-height checking interval from 10 cm to 5 cm.

This allowed the planner to identify suitable intermediate heights more effectively, particularly in narrow environments such as `efficiency_corridor`.

After this change, the average simulation time decreased to approximately 7.06 seconds.

Final performance comparison

When comparing the final implementation against the original baseline, I observed the following improvements:

- Average simulation time decreased from 8.4299 seconds to 7.0577 seconds, an improvement of approximately 16.3%.
- Total joint movement decreased by 9.5%, from 10.938 to 9.896 radians.
- Total path length decreased by 5.0%, from 2.349 m to 2.231 m.
- Average command count decreased by 9.2%, from 12.67 to 11.5 commands.

Most importantly, all 12 test cases passed successfully with zero collisions.

The `efficiency_corridor` scenario also improved from 9.65 seconds to 8.30 seconds, while its command count decreased from 16 to 14.

This confirmed that the optimizations were not just theoretical improvements; they produced measurable results against the original implementation.

4. Trade-offs and Continuity

Trade-offs and engineering considerations

Although the optimizations improved performance, I also considered the trade-offs involved.

First, some of the optimized routes travel closer to obstacles than before. For example, certain movements pass approximately 10–11 mm below the duct. However, the planner maintains the required 10 mm safety margin whenever a margin-compliant route is available.

Second, attempting direct joint movements can produce curved paths for the Tool Centre Point (TCP). These paths may be less predictable visually than simple straight movements, but they are still checked for collisions along the complete trajectory.

Finally, the faster movement strategy works well in the simulator, but I would approach real robotic hardware more cautiously. In an actual environment, I would reduce the movement speed during the final few centimetres of approach to improve positioning accuracy and safety.

Continuity testing

Another important part of this work is verifying whether the Black Box can actually preserve project knowledge across different AI conversations.

To test this, I plan to open a completely fresh AI conversation and provide only the generated `candidate/black-box/handover.md` file, without sharing the previous conversation history.

I will then ask a few questions about the project, such as:

- What is the maximum permitted `speedScale`?
- Why did the gripper fail during the first grasping attempt?
- What is the current barrier height?

The expected answers are 1.0 for the maximum speed scale, a gripper-slip fault for the initial grasping failure, and 0.42 m for the barrier height.

I will also check whether the AI provides the correct supporting references rather than simply returning the right values.

This experiment will help me determine whether the handover document contains enough accurate and structured information for another AI assistant or developer to understand the project's current state and continue the work independently.

Overall, Level 2 demonstrates how I combined structured knowledge management, source-code investigation, evidence-based debugging, and performance optimization to make the engineering workflow more reliable and easier to continue across development sessions.