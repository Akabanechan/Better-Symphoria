"""Read native-resolution buff crops. Only reference templates are scaled."""
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(ROOT / '.deps'))
import cv2
import numpy as np


def load_template(path):
    # Decode from memory so Windows paths containing non-ASCII characters work.
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'无法读取识别模板：{path.name}')
    return image


@dataclass(frozen=True)
class Reading:
    state: str = 'unknown'
    stacks: int | None = None
    seconds: int | None = None
    confidence: float = 0.0


def ink(image):
    """Isolate white glyphs with saturating 2 * min(BGR) - max(BGR)."""
    b, g, r = cv2.split(image)
    low = cv2.min(cv2.min(b, g), r)
    high = cv2.max(cv2.max(b, g), r)
    return cv2.addWeighted(low, 2, high, -1, 0)


def matches(image, templates):
    h, w = image.shape[:2]
    for name, template in templates:
        if template.shape[0] <= h and template.shape[1] <= w:
            result = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, pos = cv2.minMaxLoc(result)
            yield score, name, pos


def top_two(patch, templates):
    scores = sorted(matches(patch, templates), reverse=True)
    if not scores:
        return 0, None, 0
    best, number, _ = scores[0]
    margin = best - scores[1][0] if len(scores) > 1 else None
    return best, number, margin


def hp_lines(roi, min_height, max_height):
    h, w = roi.shape[:2]
    left, right = round(w * .17), round(w * .86)
    hsv = cv2.cvtColor(roi[:h // 2, left:right], cv2.COLOR_BGR2HSV)
    bright = cv2.inRange(hsv, (0, 0, 165), (179, 100, 255))
    rows = np.count_nonzero(bright, axis=1) > w * .48
    edges = np.flatnonzero(np.diff(rows, prepend=False, append=False))
    for start, end in edges.reshape(-1, 2):
        if min_height <= end - start <= max_height:
            yield left, right, end


class Recognizer:
    LOCAL_RADIUS = 4
    LOCAL_SCORE = .93

    def __init__(self):
        self.originals = self._load_bank('templates_native')
        self.wide_originals = self._load_bank('templates_16x9')
        self.wide = False
        self.scale = None
        self.reset()

    def reset(self):
        """Forget the old capture session without rebuilding the templates."""
        self.last_crop = None
        self.last_target = None
        self.geometry = None

    @staticmethod
    def _load_bank(folder):
        return {p.stem: load_template(p) for p in (ROOT / folder).glob('*.png')}

    def prepare(self, scale, wide=False):
        def k(value):
            return round(value * scale)

        bank = {}
        originals = self.wide_originals if wide else self.originals
        for name, image in originals.items():
            if scale != 1:
                method = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
                if not wide and scale < 1 and name.startswith('timer_'):
                    # The 16:10 timer includes a shared "s" suffix and background.
                    # Keep the numeral area distinctive at small glyph sizes.
                    image = image[:16, 5:21]
                    method = cv2.INTER_LINEAR
                size = (k(image.shape[1]), k(image.shape[0]))
                image = cv2.resize(image, size, interpolation=method)
            bank[name] = ink(image)
        self.targets, self.negatives = [], []
        for name, temp in bank.items():
            if name.startswith('timer_'):
                continue
            group = self.negatives if name.startswith('negative') else self.targets
            group.append((name, temp[k(7):k(28), k(3):k(26)].copy()))
        self.digits = [(n, bank[f'stack_{n}'][k(16):k(29), k(13):k(27)].copy()) for n in range(1, 10)]
        self.timers = [(n, bank[f'timer_{n}']) for n in range(1, 16)]
        self.scale = scale
        self.wide = wide
        self.last_target = None

    def _nearby(self, search):
        if self.last_target is None:
            return None
        px, py = self.last_target
        h, w = self.targets[0][1].shape
        r = self.LOCAL_RADIUS
        left, top = max(0, px - r), max(0, py - r)
        local = search[top:py + h + r, left:px + w + r]
        target = max(matches(local, self.targets), default=None)
        if target is None or target[0] < self.LOCAL_SCORE:
            return None
        score, name, (x, y) = target
        return score, name, (x + left, y + top)

    def read_roi(self, roi, client_size=None):
        # Reuse only a byte-identical crop. The tracker still sees each fresh
        # observation, including repeated digits used for confirmation.
        key = (client_size, roi.shape, roi.tobytes())
        if key == self.last_crop:
            return self.last_reading
        result = self.read_native(roi, client_size)
        self.last_crop, self.last_reading = key, result
        return result

    def read_native(self, roi, client_size=None):
        height, width = roi.shape[:2]
        geometry = client_size, width, height
        if self.geometry != geometry:
            self.last_target = None
            self.geometry = geometry
        # Both lossless banks were captured at 2560 client pixels across.
        # Allow 1% window rounding. For other aspects keep the original strip scale.
        w, h = client_size or (0, 0)
        wide = h > 0 and abs(9 * w - 16 * h) <= .01 * 16 * h
        standard = h > 0 and abs(10 * w - 16 * h) <= .01 * 16 * h
        scale = w / 2560 if wide or standard else round(width / 667, 4)
        if not .4 <= scale <= 3:
            return Reading()
        if scale != self.scale or wide != self.wide:
            self.prepare(scale, wide)

        def k(value):
            return round(value * scale)

        glyphs = ink(roi)
        sy, sx = round(height * .32), round(width * .15)
        search = glyphs[sy:round(height * .79), sx:round(width * .86)]
        # Recheck every candidate, including colour and digits. A changed slot
        # or ambiguous value must get a full search in this same frame.
        target = self._nearby(search)
        if target is not None:
            reading = self._decode(roi, glyphs, sx, sy, target, k)
            if reading is not None and (reading.stacks is not None or reading.seconds is not None):
                self.last_target = target[2]
                return reading

        self.last_target = None
        target = max(matches(search, self.targets), default=None)
        if target is None:
            return Reading()
        reading = self._decode(roi, glyphs, sx, sy, target, k)
        score = target[0]
        if reading is not None:
            if score >= .90 and reading.state in ('stack', 'breath'):
                self.last_target = target[2]
            return reading
        # A visible HP line or a known unrelated buff can confirm absence.
        absent = (score < .72 and any(hp_lines(roi, k(2), k(14)))) or any(
            s > .90 for s, _, _ in matches(search, self.negatives)
        )
        return Reading('absent' if absent else 'unknown', confidence=round(score, 3))

    def _decode(self, roi, glyphs, sx, sy, target, k):
        height, width = roi.shape[:2]
        score, name, (px, py) = target
        x, y = px + sx - k(3), py + sy - k(7)
        iw, ih = k(27), k(29)
        valid = score >= .83 and x >= 0 and y >= 0 and x + iw <= width and y + ih <= height
        if valid:
            hsv = cv2.cvtColor(roi[y:y + ih, x:x + iw], cv2.COLOR_BGR2HSV)
            blue = cv2.inRange(hsv, (90, 70, 60), (140, 255, 255))
            valid = cv2.countNonZero(blue) / (iw * ih) >= .23
        if not valid:
            return None
        if name.startswith('stack_'):
            patch = glyphs[y + k(15):y + k(31), x + k(12):x + k(29)]
            best, n, margin = top_two(patch, self.digits)
            if n is None or margin is None:
                return Reading()
            if best < .78 or margin < .035:
                return Reading(confidence=round(score, 3))
            return Reading('stack', stacks=n, confidence=round(min(score, best), 3))
        patch = glyphs[y + k(28):y + k(51), max(0, x - k(5)):x + k(35)]
        best, n, margin = top_two(patch, self.timers)
        seconds = n if best > .78 and margin is not None and margin > .035 else None
        return Reading('breath', seconds=seconds, confidence=round(score, 3))
