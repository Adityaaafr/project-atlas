/**
 * PROJECT ATLAS — Level 1 Mission Controller (JavaScript, js-module mode)
 *
 * Picks EM-01 from Station A and places it on Station B.
 * Everything is read from scanEnvironment() / getObjectPose(); nothing is hard-coded.
 *
 * Plan for one mission:
 *   hover above part -> descend -> grasp -> lift -> travel -> hover above station B
 *   -> descend -> release -> retreat
 *
 * Every move is tested with checkCollision() BEFORE it is executed.
 * For each travel leg the controller builds candidate routes, keeps the collision-free ones and
 * runs the FASTEST (timed with the simulator's own motion-time formula):
 *   0. one direct joint move to the goal (fewest commands)
 *   1. straight across at a travel height (every 5 cm from the lower end of the leg, and just above each obstacle)
 *   2. swing around obstacles along an arc that is further out from (or closer to) the robot base
 * Routes are first planned with 10 mm of spare clearance; if none exists, with the exact check.
 * If the exact grasp or release pose collides, the nearest free point inside the allowed tolerance is used.
 */

// ---- Tuning constants (distances in metres) ----
const HOVER_HEIGHT = 0.12;        // how far above the grasp point we hover before descending
const PLACE_CLEARANCE = 0.005;    // release the box this far above the platform (limit is 45 mm)
const OBSTACLE_CLEARANCE = 0.14;  // TCP height above an obstacle top when flying over it (box hangs below TCP)
const DETOUR_GAP = 0.10;          // how far outside/inside an obstacle a detour arc passes
const TRAVEL_MARGIN = 0.01;       // extra clearance our own check demands on travel moves
const MAX_TRAVEL_HEIGHT = 0.95;   // do not plan routes higher than this
const HEIGHT_STEP = 0.05;         // also try travel heights every 5 cm between hover and the maximum
const MAX_GRASP_ATTEMPTS = 3;     // retries after a gripper slip or a missed grasp
const SPEED_TRAVEL = 1.0;         // speedScale for travel moves (simulator limit is 1.0)
const SPEED_APPROACH = 1.0;       // speedScale for short vertical moves near the part and platform (was 0.5 in Level 1)
const POINT_STEP = 0.005;         // grid step when searching for a nearby free grasp/release point
const RELEASE_SHIFT_XY = 0.015;   // max sideways shift of the release point (placement tolerance is 25 mm)
const RELEASE_SHIFT_Z = 0.03;     // max extra release height (5 mm + 30 mm stays under the 45 mm drop limit)

/** Main entry point called by the simulator. */
export async function runMission(tools, context = {}) {
  const env = tools.scanEnvironment().data;
  const partId = env.destination.targetObjectId;
  const notes = [];

  // 1. Pick the part, retrying if the gripper slips.
  let picked = false;
  for (let attempt = 1; attempt <= MAX_GRASP_ATTEMPTS && !picked; attempt++) {
    picked = pick(tools, env, partId, notes, attempt);
    if (!picked) recoverFromSlip(tools, partId, notes);
  }
  if (!picked) return finish(tools, env, context, notes, 'pick failed');

  // 2. Carry the part to Station B and release it.
  const placed = place(tools, env, partId, notes);
  return finish(tools, env, context, notes, placed ? 'placed' : 'place failed');
}

export default runMission;

// ---------------------------------------------------------------------------
// Mission steps
// ---------------------------------------------------------------------------

/** Move above the part, descend, close the gripper and lift. Returns true if the part is held. */
function pick(tools, env, partId, notes, attempt) {
  const part = tools.getObjectPose(partId).data; // fresh reading before every attempt
  const yaw = part.yaw;                          // line the jaws up with the part

  // TCP goes to the part's centre. If the arm cannot be there without a collision, use the nearest
  // free point that is still inside the grasp zone (minus the sensor-noise bound and 4 mm spare).
  const gripper = tools.getRobotSpec().gripper;
  const noise = env.sensorModel?.maxPositionError || 0;
  const graspPoint = freePointNear(tools, part.position, yaw,
    gripper.graspRadiusXY - noise - 0.004, gripper.graspToleranceZ - 0.008);
  if (!graspPoint) {
    notes.push('no collision-free grasp point inside the grasp zone');
    return false;
  }
  const hover = above(graspPoint, HOVER_HEIGHT);

  if (!travelTo(tools, env, hover, yaw, notes, 'to part')) return false;
  if (!safeMove(tools, graspPoint, yaw, SPEED_APPROACH)) return false;

  const grasp = tools.closeGripper();
  const held = tools.inspectGripper().data.holdingObjectId === partId;
  notes.push(`attempt ${attempt}: closeGripper -> ${grasp.code}, holding=${held}`);
  if (!grasp.ok || !held) return false;

  return safeMove(tools, hover, yaw, SPEED_APPROACH); // lift straight up
}

/** Carry the held part over Station B, lower it, release it and retreat upwards. */
function place(tools, env, partId, notes) {
  const tcp = currentTcp(tools);
  const heldPart = tools.getObjectPose(partId).data;
  const yaw = heldPart.yaw; // keep the jaws turned as they were at the grasp

  // A held part is read without sensor noise, so this offset is the real grasp error.
  // Shifting the TCP by it puts the part's centre (not the TCP) on the station.
  const truePart = heldPart.position;
  const offset = [truePart[0] - tcp[0], truePart[1] - tcp[1], truePart[2] - tcp[2]];

  const dest = env.destination.position;           // where the part's centre must end up
  const idealRelease = [
    dest[0] - offset[0],
    dest[1] - offset[1],
    dest[2] - offset[2] + PLACE_CLEARANCE,
  ];
  // Normally exactly idealRelease; only if that pose collides, the nearest free point within the release limits.
  const release = freePointNear(tools, idealRelease, yaw, RELEASE_SHIFT_XY, RELEASE_SHIFT_Z);
  if (!release) {
    notes.push('no collision-free release point within the placement limits');
    return false;
  }
  const hover = above(release, HOVER_HEIGHT);

  if (!travelTo(tools, env, hover, yaw, notes, 'to station B')) return false;
  if (!safeMove(tools, release, yaw, SPEED_APPROACH)) return false;

  const open = tools.openGripper();
  notes.push(`openGripper -> ${open.code}`);
  if (!open.ok) return false;

  safeMove(tools, hover, yaw, SPEED_APPROACH); // retreat straight up
  return true;
}

/** After a failed grasp: open the jaws and lift clear so the next attempt starts cleanly. */
function recoverFromSlip(tools, partId, notes) {
  tools.openGripper();
  const yaw = tools.getObjectPose(partId).data.yaw;
  safeMove(tools, above(currentTcp(tools), HOVER_HEIGHT), yaw, SPEED_APPROACH);
  notes.push('recovered: gripper opened and lifted, re-scanning part');
}

/** Build the summary object returned to the simulator. */
function finish(tools, env, context, notes, outcome) {
  console.log(notes.join('\n'));
  return {
    controller: 'level1-route-planner',
    outcome,
    scenarioId: env.scenarioId,
    seed: context.seed ?? env.seed,
    notes,
    missionStatus: tools.getMissionStatus().data,
  };
}

// ---------------------------------------------------------------------------
// Route planning
// ---------------------------------------------------------------------------

/**
 * Travel from the current TCP position to `goal` along the FASTEST collision-free candidate route.
 * Every candidate is checked (planning costs no simulated time) and timed with the simulator's own
 * motion-time formula; the quickest one is executed.
 * First pass demands TRAVEL_MARGIN of spare room; if no route has it (tight layouts),
 * a second pass accepts any route the simulator's exact check calls collision-free.
 */
function travelTo(tools, env, goal, yaw, notes, label) {
  const start = currentTcp(tools);
  const startJoints = tools.getJointPositions().data;
  const spec = tools.getRobotSpec();
  for (const margin of [TRAVEL_MARGIN, 0]) {
    let best = null;
    for (const route of candidateRoutes(start, goal, env)) {
      const jointPath = planPath(tools, route.waypoints, yaw, margin);
      if (!jointPath) continue;
      const time = pathTime(spec, startJoints, jointPath);
      if (!best || time < best.time) best = { route, jointPath, time };
    }
    if (best) {
      notes.push(`${label}: ${best.route.name} (margin ${margin * 1000} mm, est ${best.time.toFixed(2)} s)`);
      tools.setPlannedPath([start, ...best.route.waypoints]);
      return best.jointPath.every((joints) => tools.moveJoints(joints, { speedScale: SPEED_TRAVEL }).ok);
    }
  }
  notes.push(`${label}: no collision-free route found`);
  return false;
}

/** Estimated execution time of a list of joint moves: per-move overhead + motion time of each move. */
function pathTime(spec, startJoints, jointPath) {
  let total = 0;
  let from = startJoints;
  for (const to of jointPath) {
    total += spec.timing.moveCommandOverhead + moveDuration(spec, from, to, SPEED_TRAVEL);
    from = to;
  }
  return total;
}

/**
 * Motion time of one joint move, same formula as the simulator (packages/robot-model computeJointMoveDuration):
 * each joint accelerates, cruises and decelerates; the slowest joint sets the time.
 */
function moveDuration(spec, from, to, speedScale) {
  let slowest = 0;
  for (let i = 0; i < 6; i++) {
    const dq = Math.abs(to[i] - from[i]);
    const vMax = spec.joints[i].maxVelocity * speedScale;
    const aMax = spec.joints[i].maxAcceleration * speedScale;
    const t = dq <= (vMax * vMax) / aMax ? 2 * Math.sqrt(dq / aMax) : dq / vMax + vMax / aMax;
    slowest = Math.max(slowest, t);
  }
  return slowest;
}

/**
 * List candidate routes from simplest to most complex.
 * Each route is a list of waypoints [x, y, z] that ends at `goal`.
 */
function candidateRoutes(start, goal, env) {
  const routes = [];
  const heights = travelHeights(start, goal, env.obstacles);
  const radii = detourRadii(start, goal, env.obstacles);

  // 0) one direct joint move to the goal: fewest commands, used whenever it is collision-free
  routes.push({ name: 'direct joint move', waypoints: [goal] });

  // a) and b): go straight across at each height (lowest first)
  for (const h of heights) {
    routes.push({
      name: `straight at z=${h.toFixed(2)}`,
      waypoints: [atHeight(start, h), atHeight(goal, h), goal],
    });
  }
  // c): swing around the robot base on an arc at a different radius
  for (const h of heights) {
    for (const r of radii) {
      routes.push({
        name: `arc r=${r.toFixed(2)} at z=${h.toFixed(2)}`,
        waypoints: [atHeight(start, h), ...arcPoints(start, goal, r, h), atHeight(goal, h), goal],
      });
    }
  }
  return routes.map((route) => ({ ...route, waypoints: removeRepeats(start, route.waypoints) }));
}

/**
 * Heights to try, lowest first: from the lower of start/goal, every HEIGHT_STEP up, and just above each obstacle.
 * Starting from the LOWER end lets the arm drop down first (e.g. from the high home pose to a far-out part).
 */
function travelHeights(start, goal, obstacles) {
  const base = Math.min(start[2], goal[2]);
  const heights = [];
  for (let h = base; h <= MAX_TRAVEL_HEIGHT; h += HEIGHT_STEP) heights.push(h);
  for (const obs of obstacles) {
    const top = obstacleTop(obs) + OBSTACLE_CLEARANCE;
    if (top > base && top <= MAX_TRAVEL_HEIGHT) heights.push(top);
  }
  return heights.sort((a, b) => a - b);
}

/** Arc radii to try: just outside and just inside every obstacle (measured from the robot base). */
function detourRadii(start, goal, obstacles) {
  const radii = [];
  for (const obs of obstacles) {
    const distance = Math.hypot(obs.position[0], obs.position[1]);
    const halfWidth = obstacleHalfWidth(obs);
    radii.push(distance + halfWidth + DETOUR_GAP); // outside the obstacle
    radii.push(distance - halfWidth - DETOUR_GAP); // inside the obstacle
  }
  // Prefer arcs close to the normal path (smallest change in radius first).
  const normal = (radiusOf(start) + radiusOf(goal)) / 2;
  return radii.filter((r) => r > 0.15).sort((a, b) => Math.abs(a - normal) - Math.abs(b - normal));
}

/** Three points along an arc around the base, between the start and goal angles. */
function arcPoints(start, goal, radius, height) {
  const a1 = Math.atan2(start[1], start[0]);
  const a2 = Math.atan2(goal[1], goal[0]);
  return [0.25, 0.5, 0.75].map((f) => {
    const a = a1 + (a2 - a1) * f;
    return [radius * Math.cos(a), radius * Math.sin(a), height];
  });
}

/**
 * Turn waypoints into joint targets with IK and check every segment for collisions.
 * Returns the list of joint targets, or null if any waypoint is unreachable or any segment collides.
 */
function planPath(tools, waypoints, yaw, margin) {
  let joints = tools.getJointPositions().data;
  const path = [];
  for (const point of waypoints) {
    const next = solveNear(tools, point, yaw, joints);
    if (!next || !segmentIsFree(tools, joints, next, margin)) return null;
    path.push(next);
    joints = next;
  }
  return path;
}

// ---------------------------------------------------------------------------
// Low-level helpers
// ---------------------------------------------------------------------------

/**
 * Return `center` if the arm can stand there without a collision. Otherwise return the closest
 * collision-free point at most `maxXY` sideways and `maxZ` higher (5 mm grid, nearest first), or null.
 */
function freePointNear(tools, center, yaw, maxXY, maxZ) {
  // Grid built outward from zero (i * step) so the exact centre [0, 0, 0] is always included.
  const nXY = Math.floor(maxXY / POINT_STEP);
  const nZ = Math.floor(maxZ / POINT_STEP);
  const offsets = [];
  for (let k = 0; k <= nZ; k++) {
    for (let i = -nXY; i <= nXY; i++) {
      for (let j = -nXY; j <= nXY; j++) {
        const [dx, dy, dz] = [i * POINT_STEP, j * POINT_STEP, k * POINT_STEP];
        if (Math.hypot(dx, dy) <= maxXY) offsets.push([dx, dy, dz]);
      }
    }
  }
  offsets.sort((a, b) => Math.hypot(...a) - Math.hypot(...b)); // smallest shift first, so [0, 0, 0] first

  for (const [dx, dy, dz] of offsets) {
    const point = [center[0] + dx, center[1] + dy, center[2] + dz];
    if (poseIsFree(tools, point, yaw)) return point;
  }
  return null;
}

/** True if at least one IK solution (arm configuration) for this TCP point is collision-free. */
function poseIsFree(tools, position, yaw) {
  const ik = tools.solveIK({ position, yaw });
  if (!ik.ok) return false;
  return ik.data.allSolutions.some((s) => !tools.checkCollision(s.joints).data.colliding);
}

/**
 * Check a short vertical move with checkCollision, then execute it. Returns true on success.
 * Uses the simulator's exact check (no extra margin) because here we must get close to the platform.
 */
function safeMove(tools, position, yaw, speedScale) {
  const from = tools.getJointPositions().data;
  const to = solveNear(tools, position, yaw, from);
  if (!to || !segmentIsFree(tools, from, to, 0)) return false;
  return tools.moveJoints(to, { speedScale }).ok;
}

/** IK for a top-down pose, seeded with `seedJoints` so the arm keeps the same branch. */
function solveNear(tools, position, yaw, seedJoints) {
  const ik = tools.solveIK({ position, yaw }, { seedJoints });
  return ik.ok ? ik.data.joints : null;
}

/** True if moving from one joint set to another hits nothing (arm, gripper and carried box). */
function segmentIsFree(tools, fromJoints, toJoints, safetyMargin) {
  const res = tools.checkCollision({ fromJoints, toJoints }, { safetyMargin });
  return res.ok && !res.data.colliding;
}

/** Current TCP position. */
function currentTcp(tools) {
  return tools.getEndEffectorPose().data.position;
}

/** Point `dz` metres above `p`. */
function above(p, dz) {
  return [p[0], p[1], p[2] + dz];
}

/** Same XY as `p`, at height `z`. */
function atHeight(p, z) {
  return [p[0], p[1], z];
}

/** Horizontal distance from the robot base. */
function radiusOf(p) {
  return Math.hypot(p[0], p[1]);
}

/** Top surface height of a box or cylinder obstacle. */
function obstacleTop(obs) {
  const height = obs.type === 'cylinder' ? obs.height : obs.size[2];
  return obs.position[2] + height / 2;
}

/** Half of the obstacle's largest horizontal extent (works for boxes and cylinders). */
function obstacleHalfWidth(obs) {
  if (obs.type === 'cylinder') return obs.radius;
  return Math.hypot(obs.size[0], obs.size[1]) / 2;
}

/** Drop waypoints that are (almost) the same as the previous one. */
function removeRepeats(start, waypoints) {
  const result = [];
  let prev = start;
  for (const p of waypoints) {
    if (Math.hypot(p[0] - prev[0], p[1] - prev[1], p[2] - prev[2]) > 1e-4) result.push(p);
    prev = p;
  }
  return result;
}
