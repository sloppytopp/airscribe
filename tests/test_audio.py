import os
import unittest

import numpy as np

from airscribe.decoders.audio import AudioDecoder
from tests import synth
from tests.helpers import make_rec, signal, context, wav_peak


class AudioTest(unittest.TestCase):
    def run_one(self, iq, rate, sig):
        rec, d = make_rec(self, iq, rate)
        out = AudioDecoder().run(context(rec, d, [sig]))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].status, "audio")
        got = wav_peak(os.path.join(d, out[0].files[0]["name"]))
        self.assertEqual(got[0], 48000)
        self.assertAlmostEqual(got[1], len(iq) / rate, delta=0.05)
        self.assertAlmostEqual(got[2], 1000, delta=5)
        spec = np.abs(np.fft.rfft(got[3] * np.hanning(len(got[3])))) ** 2
        peak = int(np.argmax(spec))
        self.assertGreater(spec[peak - 3:peak + 4].sum() / spec.sum(), 0.9, "tone should be clean")

    def test_narrow_fm(self):
        r = 250000
        self.run_one(synth.fm(synth.audio_tone(2 * r, r), r, 50000, 3000), r, signal(50000, 12000, "nfm"))

    def test_broadcast_fm(self):
        r = 1_000_000
        self.run_one(synth.fm(synth.audio_tone(2 * r, r), r, -150000, 50000), r, signal(-150000, 150000, "wfm"))

    def test_am(self):
        r = 250000
        self.run_one(synth.am(synth.audio_tone(2 * r, r), r, 40000), r, signal(40000, 6000, "am"))

    def test_usb_and_lsb(self):
        r = 250000
        for mode, sign in (("usb", 1), ("lsb", -1)):
            iq = synth.tone(2 * r, r, 30000 + sign * 1000, 0.4)
            low, high = (30000, 33000) if mode == "usb" else (27000, 30000)
            self.run_one(iq, r, signal(30000 + sign * 1500, 3000, mode, "Boxed by you", low, high))

    def test_forced_mode_and_skipping(self):
        r = 250000
        rec, d = make_rec(self, synth.fm(synth.audio_tone(r, r), r, 0, 3000), r)
        sig = signal(0, 12000, "none")
        self.assertEqual(AudioDecoder().run(context(rec, d, [sig])), [])
        out = AudioDecoder().run(context(rec, d, [sig], {"audio_mode": "nfm"}))
        self.assertEqual(len(out), 1)
