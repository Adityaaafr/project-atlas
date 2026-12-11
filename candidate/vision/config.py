"""All tunable numbers for the Level 3 vision pipeline live here (no magic numbers elsewhere).

Units: pixels refer to the WORKING resolution (frames are resized to WORKING_WIDTH before processing),
times are in seconds unless the name ends in _ms.
"""

# ---------------------------------------------------------------------------
# Working resolution
# ---------------------------------------------------------------------------
WORKING_WIDTH = 640                 # frames are resized to this width (keeps aspect ratio)

# ---------------------------------------------------------------------------
# Grounding (VLM) scheduling
# ---------------------------------------------------------------------------
GROUND_INTERVAL_TRACKING_S = 4.0    # periodic keyframe re-check while TRACKING
GROUND_INTERVAL_SEARCH_S = 1.5      # how often to ask again while REACQUIRING / LOST / not yet found
GROUND_LOW_CONFIDENCE = 0.45        # tracking confidence below this triggers an early re-check
GROUND_TIMEOUT_S = 20.0             # HTTP timeout for one VLM request
GROUND_MAX_RESEED_AGE_S = 3.0       # while TRACKING, a disagreeing result older than this (stream time) is not used to re-seed
GROUND_IMAGE_MAX_SIDE = 768         # frame is downscaled to this before being sent to the VLM
GROUND_JPEG_QUALITY = 85
GROUND_MIN_CONFIDENCE = 0.35        # VLM results below this confidence are treated as "not found"
GROUND_DISAGREE_IOU = 0.10          # VLM box vs our box (same frame) below this IoU = disagreement
GROUND_DISAGREE_COUNT = 2           # consecutive disagreements before we re-seed on the VLM's object
MOCK_LATENCY_S = 0.40               # simulated VLM latency in mock mode (sleeps in the worker thread only)

# ---------------------------------------------------------------------------
# Strict colour gate (color_words.py): when the prompt names a colour, only pixels of that colour can be in the mask
# ---------------------------------------------------------------------------
COLOR_MIN_SATURATION = 70           # below this a pixel is too grey to count as a hue colour
COLOR_MIN_VALUE = 40                # below this a pixel is too dark to judge its hue
ACHROMATIC_MAX_SATURATION = 45      # white / gray / silver: saturation at most this
WHITE_MIN_VALUE = 180               # white: brightness at least this (gray lies between black and white)
BLACK_MAX_VALUE = 60                # black: brightness at most this
BROWN_MAX_VALUE = 150               # brown = dark orange/red hue
COLOR_SEED_MIN_FRACTION = 0.35      # a VLM seed is rejected if less than this share of its GrabCut mask is the named colour
MOCK_MIN_AREA_FRAC = 0.0015         # mock grounder: smallest blob it reports, as a fraction of the frame

# ---------------------------------------------------------------------------
# Initial segmentation (GrabCut seeded by the VLM box)
# ---------------------------------------------------------------------------
GRABCUT_ITERATIONS = 3
GRABCUT_MAX_SIDE = 200              # ROI is downscaled so its longer side is at most this (speed)
GRABCUT_ROI_MARGIN = 0.25           # ROI = seed box grown by this fraction on each side
RESEGMENT_INTERVAL_FRAMES = 20      # refine the tracked mask with GrabCut every N frames

# ---------------------------------------------------------------------------
# Appearance model (HSV object-vs-background histogram, back-projection)
# ---------------------------------------------------------------------------
HIST_H_BINS = 16                    # 3-D HSV histogram (V is included so grey/black/white objects work too)
HIST_S_BINS = 16
HIST_V_BINS = 8
HIST_LEARN_RATE = 0.10              # how fast the colour model adapts after each confident frame
BACKPROJ_THRESHOLD = 140            # P(object | colour) * 255 needed to count a pixel as "object" (128 = 50/50)
BACKGROUND_RING = 0.5               # background sample = box grown by this fraction, minus the box

# ---------------------------------------------------------------------------
# Motion prediction (Lucas-Kanade optical flow)
# ---------------------------------------------------------------------------
FLOW_MAX_POINTS = 60
FLOW_QUALITY = 0.01
FLOW_MIN_DISTANCE = 4
FLOW_MIN_POINTS = 6                 # fewer tracked points than this -> fall back to constant velocity
FLOW_WIN_SIZE = 15
FLOW_PYR_LEVELS = 2
SEARCH_MARGIN = 0.3                 # search window = predicted box grown by this fraction, and by the max jump

# ---------------------------------------------------------------------------
# Mask cleaning
# ---------------------------------------------------------------------------
MORPH_OPEN_KERNEL = 3               # removes speckle noise
MORPH_CLOSE_KERNEL = 7              # fills small holes / gaps
MIN_COMPONENT_AREA_PX = 60          # connected components smaller than this are discarded
MIN_TARGET_AREA_PX = 120            # a target smaller than this counts as "not visible"

# ---------------------------------------------------------------------------
# Plausibility gates (teleport / noise rejection)
# ---------------------------------------------------------------------------
MAX_JUMP_FRAC_PER_S = 1.2           # max centroid speed, as a fraction of the frame diagonal per second
MAX_JUMP_MIN_PX = 25                # ... but always allow at least this many pixels per frame
AREA_RATIO_MIN = 0.35               # new area / previous area must stay inside [MIN, MAX]
AREA_RATIO_MAX = 2.8
APPEARANCE_MIN_SIMILARITY = 0.45    # 1 - Bhattacharyya distance between candidate and model colour histograms
LEAK_DILATE_FRAC = 0.25             # candidate is clipped to the predicted mask grown by this fraction of its size

# ---------------------------------------------------------------------------
# Tracking state machine
# ---------------------------------------------------------------------------
MISSES_TO_LOST = 8                  # consecutive frames without a valid mask before TRACKING -> LOST
CONFIRM_FRAMES = 3                  # consecutive valid frames needed for REACQUIRING -> TRACKING
LOCAL_REACQ_MIN_SIMILARITY = 0.60   # stricter colour similarity for re-acquiring without the VLM
LOCAL_REACQ_AREA_RATIO = (0.4, 2.5) # re-acquired blob area vs the reference area
REFERENCE_AREA_RATE = 0.1           # reference area = slow moving average of the tracked area (ignores brief occlusion)

# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------
NEAR_CIRCULAR_RATIO = 1.15          # long/short side ratio below this -> orientation flagged ambiguous

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
MASK_ALPHA = 0.45
ARROW_LENGTH_FRAC = 0.6             # orientation arrow length as a fraction of the oriented box length
