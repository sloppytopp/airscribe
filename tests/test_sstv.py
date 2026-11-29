import os
import unittest

import numpy as np
from PIL import Image

from airscribe.decoders.aprs import AprsDecoder
from airscribe.decoders.sstv import SstvDecoder
from tests import synth
from tests.helpers import make_rec, context, signal

RATE = 48000


def over_fm(mode):
    f, _ = synth.sample_tones(synth.sstv_tones(synth.test_picture(), mode), RATE)
    audio = 0.8 * np.sin(2 * np.pi * np.cumsum(f) / RATE)
    iq = synth.fm(audio, RATE, 5000, 3000)
    return iq + synth.noise(len(iq), 0.02)


def over_usb(mode, carrier=3000, mistune=120):
    f, _ = synth.sample_tones(synth.sstv_tones(synth.test_picture(), mode), RATE)
    iq = (0.5 * np.exp(2j * np.pi * np.cumsum(carrier + mistune + f) / RATE)).astype(np.complex64)
    return iq + synth.noise(len(iq), 0.02)


class SstvTest(unittest.TestCase):
    def decode(self, iq, sig):
        rec, d = make_rec(self, iq, RATE)
        return SstvDecoder().run(context(rec, d, [sig])), d

    def compare(self, out, d, lines=256):
        got = np.array(Image.open(os.path.join(d, out.files[0]["name"])), float)
        self.assertEqual(got.shape, (256, 320, 3))
        error = np.abs(got[:lines] - synth.test_picture()[:lines].astype(float)).mean()
        self.assertLess(error, 25)

    def test_martin_over_fm(self):
        out, d = self.decode(over_fm("M1"), signal(5000, 12000))
        self.assertEqual([(r.status, "Martin M1" in r.title) for r in out], [("decoded", True)])
        self.compare(out[0], d)

    def test_scottie_over_mistuned_sideband(self):
        out, d = self.decode(over_usb("S1"), signal(4900, 1800, "usb"))
        self.assertEqual([(r.status, "Scottie S1" in r.title) for r in out], [("decoded", True)])
        self.compare(out[0], d)

    def test_cut_off_picture_is_partial(self):
        iq = over_usb("M1")
        out, d = self.decode(iq[: 50 * RATE], signal(4900, 1800, "usb"))
        self.assertEqual([r.status for r in out], ["partial"])
        self.compare(out[0], d, lines=100)

    def test_brief_signals_are_not_searched(self):
        from airscribe.decoders import sstv
        from unittest import mock
        rec, d = make_rec(self, synth.noise(30 * RATE, 0.1), RATE)
        brief = signal(4900, 1800)
        brief.t_start, brief.t_end = 3.0, 4.0
        with mock.patch.object(sstv, "track", wraps=sstv.track) as spy:
            SstvDecoder().run(context(rec, d, [brief]))
        self.assertEqual(spy.call_count, 0)

    def test_scattered_bursts_are_not_searched(self):
        from airscribe.decoders import sstv
        from unittest import mock
        rec, d = make_rec(self, synth.noise(30 * RATE, 0.1), RATE)
        scattered = signal(4900, 1800, duty=0.1)
        with mock.patch.object(sstv, "track", wraps=sstv.track) as spy:
            SstvDecoder().run(context(rec, d, [scattered]))
        self.assertEqual(spy.call_count, 0)

    def test_aircraft_frequency_is_skipped_with_a_reason(self):
        rec, _ = make_rec(self, synth.noise(30 * RATE, 0.1), RATE, 1090e6)
        self.assertIn("aircraft", SstvDecoder().check(rec))
        self.assertIn("aircraft", AprsDecoder().check(rec))

    def test_noise_and_plain_tone_give_nothing(self):
        for iq in (synth.noise(30 * RATE, 0.3, 2), synth.tone(30 * RATE, RATE, 4900)):
            out, _ = self.decode(iq, signal(4900, 1800, "usb"))
            self.assertEqual(out, [])
