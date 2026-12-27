"""Offline calibration regression tests. No capture, settings or game needed."""
import unittest
from unittest.mock import patch

import azur_promilia_recognizer as recognition
from azur_promilia_recognizer import Reading, Recognizer, np, cv2
from azur_promilia_buff_tracker import BuffTracker


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.reader = Recognizer()

    @staticmethod
    def sample(bank, icon, timer=None, slot=0):
        strip = np.zeros((102, 600, 3), dtype=np.uint8)
        x = 113 + slot*31
        strip[40:69, x:x+27] = bank[icon]
        if timer:
            glyph = bank[f'timer_{timer}']
            h, w = glyph.shape[:2]
            strip[68:68+h, x+3:x+3+w] = glyph
        return strip

    def test_wide(self):
        bank = self.reader.wide_originals
        for n in range(1, 10):
            frame = self.sample(bank, f'stack_{n}')
            for size, shape, method in [
                    ((2560, 1440), (600, 102), cv2.INTER_AREA),
                    ((1920, 1080), (450, 76), cv2.INTER_AREA),
                    ((3840, 2160), (900, 153), cv2.INTER_CUBIC)]:
                with self.subTest(size=size, stacks=n):
                    scaled = cv2.resize(frame, shape, interpolation=method)
                    r = self.reader.read_roi(scaled, size)
                    self.assertEqual((r.state,r.stacks), ('stack',n))
        for n in range(1, 16):
            frame = self.sample(bank, 'breath', n, slot=int(n <= 2))
            r = self.reader.read_roi(frame, (2560,1440))
            self.assertEqual((r.state,r.seconds), ('breath',n))
        for name in bank:
            if name.startswith('negative'):
                r = self.reader.read_roi(self.sample(bank, name), (2560,1440))
                self.assertNotIn(r.state, ('stack','breath'))

    def test_switching_client_with_identical_pixels(self):
        # Same crop shape after a width-only resize, same scale after a height-only resize.
        r = self.reader
        frame = self.sample(r.wide_originals, 'stack_6')
        self.assertEqual(r.read_roi(frame, (2560,1440)).stacks, 6)
        r.read_roi(frame, (2304,1440))
        self.assertFalse(r.wide)
        self.assertEqual(r.scale, 2304 / 2560)
        self.assertEqual(r.read_roi(frame, (2560,1440)).stacks, 6)
        self.assertTrue(r.wide)
        for n in range(1,10):
            ref = self.sample(r.originals, f'stack_{n}')
            old = np.pad(ref, ((0,11),(33,34),(0,0)))
            self.assertEqual(r.read_roi(old,(2560,1600)).stacks,n)
            self.assertFalse(r.wide)
        self.assertEqual(r.read_roi(frame,(2560,1440)).stacks,6)

    def test_nearby_search_and_slot_changes(self):
        reader = self.reader
        size = (2560, 1440)
        bank = reader.wide_originals
        widths = []
        original = recognition.matches

        def log_search(image, templates):
            if templates is reader.targets:
                widths.append(image.shape[1])
            yield from original(image, templates)

        with patch.object(recognition, 'matches', log_search):
            self.assertEqual(reader.read_roi(self.sample(bank, 'stack_1'), size).stacks, 1)
            full = widths.pop()
            shifted = np.roll(self.sample(bank, 'stack_2'), 3, axis=1)
            self.assertEqual(reader.read_roi(shifted, size).stacks, 2)
            self.assertEqual(len(widths), 1)
            self.assertLess(widths.pop(), full)
            moved = self.sample(bank, 'breath', 15, slot=3)
            self.assertEqual(reader.read_roi(moved, size).seconds, 15)
            self.assertEqual(len(widths), 2)
            self.assertEqual(widths[-1], full)
            widths.clear()
            self.assertEqual(reader.read_roi(moved, size).seconds, 15)
            self.assertEqual(widths, [])
            reader.reset()
            self.assertEqual(reader.read_roi(moved, size).seconds, 15)
            self.assertEqual(widths, [full])
            # A visually similar but colourless glyph must not keep the lock.
            fake = np.repeat(recognition.ink(moved)[:, :, None], 3, axis=2)
            self.assertNotIn(reader.read_roi(fake, size).state, ('stack', 'breath'))
            self.assertIsNone(reader.last_target)
            self.assertEqual(widths[-1], full)

    def test_missing_timer_rechecks_full_strip(self):
        reader = self.reader
        bank = reader.wide_originals
        size = (2560, 1440)
        reader.read_roi(self.sample(bank, 'breath', 15), size)
        with patch.object(reader, '_decode', wraps=reader._decode) as decode:
            r = reader.read_roi(self.sample(bank, 'breath'), size)
            self.assertEqual((r.state, r.seconds), ('breath', None))
            self.assertEqual(decode.call_count, 2)

    def test_16x10_from_lossless_capture(self):
        bank = self.reader.originals
        for size, shape, method in [
                ((1920, 1200), (500, 85), cv2.INTER_AREA),
                ((2560, 1600), (667, 113), cv2.INTER_AREA),
                ((3840, 2400), (1000, 170), cv2.INTER_CUBIC)]:
            for n in range(1, 25):
                with self.subTest(size=size, sample=n):
                    frame = np.full((113, 667, 3), (24, 43, 38), dtype=np.uint8)
                    icon = f'stack_{n}' if n <= 9 else 'breath'
                    frame[44:73, 146:173] = bank[icon]
                    if n > 9:
                        frame[74:92, 143:179] = bank[f'timer_{n-9}']
                    reading = self.reader.read_roi(cv2.resize(frame, shape, interpolation=method), size)
                    self.assertFalse(self.reader.wide)
                    self.assertEqual(self.reader.scale, size[0] / 2560)
                    if n <= 9:
                        self.assertEqual((reading.state, reading.stacks), ('stack', n))
                    else:
                        self.assertEqual((reading.state, reading.seconds), ('breath', n-9))

    def test_same_width_uses_distinct_banks_at_the_same_scale(self):
        for size, height, width, wide in [
                ((1920, 1080), 76, 450, True),
                ((1920, 1200), 85, 500, False),
                ((1920, 1080), 76, 450, True)]:
            self.reader.read_roi(np.zeros((height, width, 3), dtype=np.uint8), size)
            self.assertEqual(self.reader.wide, wide)
            self.assertEqual(self.reader.scale, .75)

    def test_lingering_last_second(self):
        tracker = BuffTracker()
        last = Reading('breath',seconds=1)
        tracker.update(last,0)
        self.assertEqual(tracker.update(last,.1).state,'breath')
        self.assertTrue(tracker.expire(1.11))
        for t in (1.12,1.23,1.42):
            self.assertEqual(tracker.update(last,t).state,'absent')
        fresh = Reading('breath',seconds=15)
        tracker.update(fresh,1.5)
        self.assertEqual(tracker.update(fresh,1.6).seconds,15)


if __name__ == '__main__':
    unittest.main()
