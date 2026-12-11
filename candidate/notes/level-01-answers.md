# Level 1 — Engineering Answers

1. Language and Routing Approach

I implemented the robot controller using JavaScript in js-module mode, specifically in `candidate/controller/missionController.js`. Since it runs within the existing Node.js simulation environment, I didn't need to introduce any additional processes or setup.

One of my main objectives was to make the controller adaptable to different scenarios rather than relying on hard-coded positions. To achieve this, I used `scanEnvironment()` and `getObjectPose()` to obtain the positions of objects and obstacles dynamically.

The overall mission follows a sequence of operations: first, the robot moves above the object, descends towards it, grasps it, and lifts it. It then travels towards Station B, positions itself above the destination, descends, releases the object, and finally retreats.

For movement between locations, I developed a route-planning approach that generates multiple possible paths, starting with the simplest one. Before executing a route, I check every movement segment using `checkCollision({fromJoints, toJoints})`. The robot only selects a route if all its segments pass the collision checks.

I considered three types of routes:

1. A direct horizontal movement at the current hover height.
2. A straight movement at higher elevations, checking heights at 10 cm intervals and also considering positions just above obstacles.
3. An arc-shaped route around the robot base, considering different radii around obstacles and checking the same candidate heights.

Based on the environment, the controller selects different routes. For example, the baseline scenario uses a straight route at a height of 0.21 m. The barrier scenario requires the robot to move above the barrier at 0.51 m, while the inner rack scenario uses a height of 0.40 m to clear the low guard.

In the tall pillar scenario, moving above the obstacle isn't practical, so the controller selects an arc-shaped route around its inner side at a radius of 0.37 m.

Another important implementation detail is how I handle inverse kinematics. Instead of solving each waypoint independently, I use the previous waypoint's joint configuration as the initial seed for the next calculation. This helps maintain a consistent arm configuration and prevents unnecessary changes between different IK solutions.

2. The Most Important Simulator Rule

The most important thing I learned about the simulator was that collision detection must account for the object being carried by the robot, not just the robot itself.

When the robot picks up a part, an 80 mm box hangs below the Tool Centre Point (TCP). This changes the robot's effective geometry. A movement that is safe with an empty gripper might cause a collision once the robot is carrying something.

To handle this, I used swept collision checking, which evaluates the movement along the entire path rather than checking only the starting and ending positions. I perform these checks before executing each movement segment.

I also introduced an additional 10 mm safety margin for travel movements to maintain clearance from obstacles.

However, I had to treat the final descent differently. The robot needs to bring the carried object very close to the destination platform before releasing it. Applying the same 10 mm margin during this operation could prevent the robot from reaching the required release position.

Therefore, I use the simulator's exact collision check for these short vertical movements and release the object 5 mm above the platform, keeping the drop distance within the permitted 45 mm limit.

3. Fault Handling and Sensor Uncertainty

I also worked on making the controller more reliable when unexpected gripping failures or sensor inaccuracies occur.

Gripper slip recovery

After calling `closeGripper()`, I don't simply assume that the object has been picked up successfully. I check both the returned error code and `inspectGripper().holdingObjectId` to confirm whether the gripper is actually holding the object.

If I encounter a `GRIPPER_SLIP_FAULT` or discover that the gripper is empty, the controller performs a recovery sequence. It opens the gripper, lifts the robot vertically, reads the object's position again, and retries the grasp. This process is limited to three attempts.

For example, in the `soak_test_fault` scenario, the first attempt encountered a gripper slip, but the second attempt successfully picked up the object.

Handling sensor noise

Another important challenge was understanding how the simulator generates sensor noise.

After examining the simulation engine, I discovered that the sensor offset is generated once per object for a particular random seed. It remains fixed rather than changing with every reading. The noise is also applied only while the object is not being held.

This meant that repeatedly reading the object's position and averaging the results would not improve accuracy because the readings contain the same offset.

Fortunately, the maximum noise is ±10 mm, which is comfortably within the 32 mm grasp radius. Therefore, the robot can still successfully grasp the object using its measured centre.

After the object is picked up, its reported position is no longer affected by sensor noise. I use this information to calculate the actual offset between the object and the robot's TCP. I then compensate for that offset when calculating the release position.

This is important because I want the centre of the carried object, rather than the TCP itself, to align with the intended destination.

With this compensation enabled, I achieved placement errors between 0.0 mm and 0.2 mm even with sensor noise enabled.

 4. Custom Scenario, Limitations and Personal Verification

To test whether my controller could handle more complicated environments, I created a custom scenario in `candidate/experiments/custom_twin_columns.json`.

The scenario contains an inner box-shaped column with a height of 0.60 m and an outer cylindrical obstacle with a height of 0.90 m. There is a narrow gap between the two obstacles, and I also introduced shifted station positions, a rotated object, sensor noise, and a gripper-slip fault.

The controller successfully completed this scenario using an arc-shaped route through the gap at a radius of 0.51 m and a height of 0.51 m.

I tested it using seeds 42, 7, 77 and 123, and all four runs passed.

Limitations I identified

Although the controller handles the tested scenarios successfully, there are still some situations where it could fail.

- If a route requires two different detours in sequence, the current planner may struggle because it considers only one arc radius for a particular route.
- If obstacles block every available height at the selected arc radius, the planner may not find a valid path.
- If a destination station is positioned too close to an obstacle, the final vertical descent could cause a collision because the current implementation always descends in a straight line.

What I personally verified

During development, I also investigated several problems directly instead of relying only on the AI's suggestions.

One example was understanding the sensor-noise model. I inspected `packages/simulation-engine/index.js` and confirmed that the noise offset is generated once per object per seed and is disabled while the object is being held. This helped me understand why compensating for the measured object-to-TCP offset was more appropriate than averaging repeated sensor readings.

Another important investigation involved a collision in my initial custom scenario. I originally used a 0.90 m inner column, but every candidate route failed. Rather than weakening the collision checks, I examined the robot's home configuration using `checkCollision()`. I discovered that the forearm was already intersecting the column, with a clearance of -38 mm. This meant the initial environment itself was not feasible for the robot. I corrected the scenario by reducing the inner column height to 0.60 m.

I also investigated why different routes were failing in the tighter layout. The diagnostic output identified specific collisions: the gripper was only 8 mm from the column at the home position, the upper arm collided with the obstacle at lower heights, and the carried box could hit the outer column at intermediate heights. These findings helped me make informed decisions about route selection and collision margins rather than changing the planner blindly.

Finally, I checked the determinism of the simulation by running every scenario twice with the same random seed. I compared simulation time, path length, total joint movement, command count, and placement error. The results were identical across repeated runs.

Overall, my focus was not just to make the robot complete its task, but to build a controller that could adapt to different environments, recover from failures, account for sensor uncertainty, and make decisions based on actual collision and simulation data.