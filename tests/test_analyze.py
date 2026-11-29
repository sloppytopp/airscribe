import os
import tempfile
import unittest

from airscribe.iqsource import open_recording
from airscribe.analyze import analyze
from tests import synth

RATE = 1_000_000


class AnalyzeTest(unittest.TestCase):
    def rec(self, iq, freq=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = synth.write_raw(os.path.join(self.tmp.name, "a.cu8"), iq, "cu8")
        over = {"sample_rate": RATE}
        if freq:
            over["center_freq"] = freq
        return open_recording(path, over)

    def test_two_tones_found(self):
        iq = synth.noise(RATE, 0.03) + synth.tone(RATE, RATE, -200000, 0.2) + synth.tone(RATE, RATE, 150000, 0.1)
        a = analyze(self.rec(iq))
        offs = sorted(s.offset for s in a.signals)
        self.assertEqual(len(offs), 2, a.signals)
        self.assertAlmostEqual(offs[0], -200000, delta=3000)
        self.assertAlmostEqual(offs[1], 150000, delta=3000)
        self.assertEqual(a.image.shape[2], 3)

    def test_short_burst_found_with_its_time(self):
        iq = synth.noise(2 * RATE, 0.03)
        iq[RATE:RATE + 30000] += synth.tone(30000, RATE, 100000, 0.4)
        a = analyze(self.rec(iq))
        s = min(a.signals, key=lambda s: abs(s.offset - 100000))
        self.assertAlmostEqual(s.offset, 100000, delta=3000)
        self.assertAlmostEqual(s.t_start, 1.0, delta=0.05)
        self.assertLess(s.duty, 0.2)

    def test_noise_gives_no_signals(self):
        for level in (0.005, 0.05, 0.3):
            self.assertEqual(analyze(self.rec(synth.noise(3 * RATE, level, seed=7))).signals, [])

    def test_receiver_dc_spike_ignored(self):
        iq = synth.noise(RATE, 0.03) + 0.15
        self.assertEqual(analyze(self.rec(iq)).signals, [])

    def test_voice_with_a_carrier_is_called_am(self):
        r = 250000
        iq = synth.am(synth.audio_tone(4 * r, r, 440), r, -85000, 0.15) + synth.noise(4 * r, 0.03)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = synth.write_raw(os.path.join(tmp.name, "am.cu8"), iq, "cu8")
        found = analyze(open_recording(path, {"sample_rate": r})).signals
        self.assertEqual([(s.mode, s.kind.startswith("AM")) for s in found], [("am", True)])

    def test_very_short_file(self):
        self.assertEqual(analyze(self.rec(synth.noise(100))).signals, [])


if __name__ == "__main__":
    unittest.main()


class MemoryTest(unittest.TestCase):
    def test_huge_recording_is_read_in_small_pieces(self):
        from airscribe.analyze import spectra

        class Stop(Exception):
            pass

        class Huge:
            n_samples, sample_rate = 20_000_000_000, 2_400_000
            asked = []

            def read(self, start, count):
                self.asked.append(count)
                raise Stop

        with self.assertRaises(Stop):
            spectra(Huge())
        self.assertLessEqual(Huge.asked[0], 1 << 20)


class RealWorldTest(unittest.TestCase):
    """Cases seen on real dongle recordings."""
    R = 1_024_000

    def found(self, iq, centre=98_372_000):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = synth.write_raw(os.path.join(tmp.name, "r.cu8"), iq, "cu8")
        return analyze(open_recording(path, {"sample_rate": self.R, "center_freq": centre})).signals

    def test_weak_steady_whistle_is_not_called_voice(self):
        n = 4 * self.R
        for amp in (0.004, 0.008, 0.02):
            got = self.found(synth.noise(n, 0.05, 21) + synth.tone(n, self.R, 150_000, amp), 150e6)
            self.assertEqual([(s.mode, s.kind) for s in got], [("none", "Plain carrier (guess)")], amp)

    def test_weak_voice_with_carrier_is_still_am(self):
        n = 4 * self.R
        voice = synth.audio_tone(n, self.R, 700)
        got = self.found(synth.noise(n, 0.05, 22) + synth.am(voice, self.R, 150_000, 0.03), 150e6)
        self.assertEqual([s.mode for s in got], ["am"])

    def test_narrow_whistle_inside_the_broadcast_band_is_interference(self):
        # real dongle spurs carry their own hum, so they are not bare carriers
        n = 4 * self.R
        hum = synth.tone(n, self.R, 150_000, 0.03)
        for side, amp in ((-507, 0.015), (196, 0.01)):
            hum = hum + synth.tone(n, self.R, 150_000 + side, amp)
        got = self.found(synth.noise(n, 0.05, 24) + hum)
        self.assertEqual([(s.mode, "interference" in s.kind) for s in got], [("none", True)])

    def test_station_cut_off_by_the_edge_is_not_played(self):
        n = 2 * self.R
        audio = synth.audio_tone(n, self.R, 900)
        for offset in (-500_000, 500_000):
            got = self.found(synth.noise(n, 0.03, 23) + synth.fm(audio, self.R, offset, 20_000, 0.2))
            # the synthetic signal also wraps to the far side as a small scrap; judge the station itself
            station = [s for s in got if s.width > 15000]
            self.assertEqual([(s.mode, "edge" in s.kind) for s in station], [("none", True)], offset)
