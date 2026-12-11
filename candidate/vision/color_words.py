"""Colour words -> HSV pixel ranges. Used for the strict colour gate and by the offline mock grounder.

If the prompt names a colour ("the GREEN box"), only pixels of that colour may ever be part of the mask.
OpenCV HSV: hue 0..179, saturation 0..255, value 0..255. All limits live in config.py.
"""

import re

import cv2
import numpy as np

import config

S, V = config.COLOR_MIN_SATURATION, config.COLOR_MIN_VALUE
GRAY_S = config.ACHROMATIC_MAX_SATURATION

# name -> list of (h_lo, h_hi, s_lo, s_hi, v_lo, v_hi); a pixel matches if it falls in ANY of the ranges
COLOR_RANGES = {
    'red':    [(0, 10, S, 255, V, 255), (170, 179, S, 255, V, 255)],    # red wraps around hue 0
    'orange': [(11, 22, S, 255, V, 255)],
    'yellow': [(23, 35, S, 255, V, 255)],
    'green':  [(36, 85, S, 255, V, 255)],
    'cyan':   [(86, 100, S, 255, V, 255)],
    'blue':   [(101, 130, S, 255, V, 255)],
    'purple': [(131, 145, S, 255, V, 255)],
    'pink':   [(146, 169, S, 255, V, 255)],
    'brown':  [(0, 22, S, 255, V, config.BROWN_MAX_VALUE)],
    'white':  [(0, 179, 0, GRAY_S, config.WHITE_MIN_VALUE, 255)],
    'black':  [(0, 179, 0, 255, 0, config.BLACK_MAX_VALUE)],
    'gray':   [(0, 179, 0, GRAY_S, config.BLACK_MAX_VALUE, config.WHITE_MIN_VALUE)],
}
SYNONYMS = {'grey': 'gray', 'silver': 'gray', 'violet': 'purple', 'magenta': 'pink', 'teal': 'cyan'}
_WORDS = re.compile(r'\b(' + '|'.join(list(COLOR_RANGES) + list(SYNONYMS)) + r')\b', re.IGNORECASE)


def find_color(description):
    """The FIRST colour word in the description (synonyms mapped), or None. 'the green box' -> 'green'."""
    match = _WORDS.search(description or '')
    if not match:
        return None
    word = match.group(1).lower()
    return SYNONYMS.get(word, word)


def resolve_color(option, description):
    """--target-color: 'auto' = first colour word in the prompt, 'none' = no gate, or a colour name."""
    if option in (None, 'auto'):
        return find_color(description)
    if option == 'none':
        return None
    name = SYNONYMS.get(option.lower(), option.lower())
    if name not in COLOR_RANGES:
        raise ValueError(f'unknown colour {option!r}; use auto, none or one of: {", ".join(COLOR_RANGES)}')
    return name


def color_mask(hsv, name):
    """uint8 0/255 mask of the pixels of colour `name` in an HSV image (or crop)."""
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for h_lo, h_hi, s_lo, s_hi, v_lo, v_hi in COLOR_RANGES[name]:
        mask |= cv2.inRange(hsv, (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi))
    return mask
