import os
import tempfile
import unittest
import numpy as np

from airscribe.iqsource import open_recording, RecordingError
from airscribe.dsp import channel
from tests import synth

RATE = 250000
N = 25000


def put(path, data):
    with open(path, "wb") as f:
        f.write(data)


def peak_hz(x, rate):
    spec = np.abs(np.fft.fft(x[: 1 << 14]))
    return np.fft.fftfreq(1 << 14, 1 / rate)[np.argmax(spec)]


class InputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.iq = synth.tone(N, RATE, 30000)

    def tearDown(self):
        self.tmp.cleanup()

    def p(self, name):
        return os.path.join(self.d, name)

    def check(self, rec, fmt):
        self.assertEqual(rec.fmt, fmt)
        self.assertEqual(rec.n_samples, N)
        x = rec.read(0, N)
        self.assertEqual(x.dtype, np.complex64)
        self.assertAlmostEqual(peak_hz(x, RATE), 30000, delta=40)
        self.assertAlmostEqual(float(np.mean(np.abs(x))), 0.5, delta=0.02)

    def test_raw_formats_by_extension(self):
        for fmt in ("cu8", "cs8", "cs16", "cf32"):
            path = synth.write_raw(self.p("a." + fmt), self.iq, fmt)
            rec = open_recording(path, {"sample_rate": RATE})
            self.check(rec, fmt)
            self.assertEqual(rec.sources["fmt"], "extension")
            self.assertEqual(rec.sources["sample_rate"], "you")

    def test_wav_variants(self):
        for kind, fmt in (("u8", "cu8"), ("s16", "cs16"), ("f32", "cf32")):
            path = synth.write_wav(self.p(kind + ".wav"), self.iq, RATE, kind, center=433920000)
            rec = open_recording(path)
            self.check(rec, fmt)
            self.assertEqual(rec.sample_rate, RATE)
            self.assertEqual(rec.center_freq, 433920000)

    def test_sigmf_pair_and_data_file(self):
        for dt, fmt in (("cu8", "cu8"), ("ci8", "cs8"), ("ci16_le", "cs16"), ("cf32_le", "cf32")):
            base = self.p("s_" + dt)
            meta = synth.write_sigmf(base, self.iq, dt, RATE, 98000000)
            for path in (meta, base + ".sigmf-data"):
                rec = open_recording(path)
                self.check(rec, fmt)
                self.assertEqual((rec.sample_rate, rec.center_freq), (RATE, 98000000))
                self.assertEqual(rec.sources["center_freq"], "sigmf")

    def test_sigmf_archive(self):
        path = synth.write_sigmf_archive(self.p("arc"), self.iq, "ci16_le", RATE, 1000000)
        self.check(open_recording(path), "cs16")

    def test_sigmf_unsupported_type_is_plain_error(self):
        meta = self.p("r.sigmf-meta")
        put(meta, synth.sigmf_meta("rf32_le", RATE, 0).encode())
        put(self.p("r.sigmf-data"), b"\0" * 64)
        with self.assertRaisesRegex(RecordingError, "rf32_le"):
            open_recording(meta)

    def test_file_names_give_settings(self):
        cases = {
            "gqrx_20260101_120000_433920000_250000_fc.raw": ("cf32", 433920000, 250000),
            "g001_433.92M_250k.cu8": ("cu8", 433920000, 250000),
        }
        for name, (fmt, freq, rate) in cases.items():
            synth.write_raw(self.p(name), self.iq, fmt)
            rec = open_recording(self.p(name))
            self.assertEqual((rec.fmt, rec.center_freq, rec.sample_rate), (fmt, freq, rate), name)
        path = synth.write_wav(self.p("SDRSharp_20260101_120000Z_144390000Hz_IQ.wav"), self.iq, RATE, "s16")
        self.assertEqual(open_recording(path).center_freq, 144390000)

    def test_unnamed_file_format_and_rate_are_guesses(self):
        quiet = self.iq * 0.1 + synth.noise(N, 0.02)
        for fmt in ("cu8", "cs8", "cs16", "cf32"):
            rec = open_recording(synth.write_raw(self.p(fmt + "_x.bin"), quiet, fmt))
            self.assertEqual(rec.fmt, fmt)
            self.assertEqual(rec.sources["fmt"], "guess")
            self.assertEqual(rec.sources["sample_rate"], "guess")
            self.assertEqual(rec.sample_rate, 2048000)
            self.assertIsNone(rec.center_freq)

    def test_empty_missing_and_odd_length(self):
        open(self.p("e.cu8"), "wb").close()
        with self.assertRaises(RecordingError):
            open_recording(self.p("e.cu8"))
        with self.assertRaises(RecordingError):
            open_recording(self.p("nothing.cu8"))
        with open(self.p("odd.cu8"), "wb") as f:
            f.write(b"\x80" * 2001)
        rec = open_recording(self.p("odd.cu8"))
        self.assertEqual(rec.n_samples, 1000)
        self.assertTrue(any("incomplete" in n for n in rec.notes))
        put(self.p("bad.sigmf-meta"), b"{not json")
        with self.assertRaises(RecordingError):
            open_recording(self.p("bad.sigmf-meta"))
        put(self.p("bad.wav"), b"RIFF\x00")
        with self.assertRaises(RecordingError):
            open_recording(self.p("bad.wav"))

    def test_channel_moves_offset_to_zero_across_blocks(self):
        iq = synth.tone(1_000_000, 1_000_000, 201000)
        rec = open_recording(synth.write_raw(self.p("c.cf32"), iq, "cf32"), {"sample_rate": 1_000_000})
        rate, blocks = channel(rec, 200000, 10000, 40000, block=70001)
        y = np.concatenate(list(blocks))
        self.assertGreaterEqual(rate, 40000)
        self.assertAlmostEqual(len(y), rate, delta=rate * 0.01)
        self.assertAlmostEqual(peak_hz(y[200:], rate), 1000, delta=10)
        # no clicks at block joins: phase step stays constant
        step = np.angle(y[201:] * np.conj(y[200:-1]))
        self.assertLess(np.std(step), 0.01)

    def test_channel_rejects_a_neighbour(self):
        for rate, min_rate in ((250000, 250000), (1_024_000, 48000)):
            iq = synth.tone(rate, rate, 1000, 0.3) + synth.tone(rate, rate, 20000, 0.3)
            rec = open_recording(synth.write_raw(self.p("n.cf32"), iq, "cf32"), {"sample_rate": rate})
            out_rate, blocks = channel(rec, 0, 24000, min_rate)
            y = np.concatenate(list(blocks))[500:-500]
            spec = np.abs(np.fft.fft(y * np.blackman(len(y)))) ** 2
            f = np.fft.fftfreq(len(y), 1 / out_rate)
            wanted = spec[np.abs(f - 1000) < 100].sum()
            leak = spec[np.abs(f - 20000) < 100].sum()
            self.assertLess(leak, wanted * 1e-4, rate)

    def test_decimator_matches_plain_filtering_in_any_block_size(self):
        from airscribe.dsp import Decimator
        x = synth.noise(40000, 0.3, 8)
        for factor, cutoff in ((1, 5000), (4, 7500), (8, 12000)):
            d = Decimator(factor, 250000, cutoff, sharp=True)
            got = np.concatenate([d(x[i:i + 3001]) for i in range(0, len(x), 3001)])
            full = np.convolve(np.concatenate((np.zeros(len(d.taps) - 1), x)), d.taps, "valid")[::factor]
            np.testing.assert_allclose(got, full[: len(got)], atol=1e-4)
            self.assertGreaterEqual(len(got), len(x) // factor - 1)

    def test_band_names_in_file_names_are_not_sample_rates(self):
        for name in ("dipole_40m_evening.cu8", "2m_repeater.cu8", "80m.cu8"):
            rec = open_recording(synth.write_raw(self.p(name), self.iq, "cu8"))
            self.assertEqual((rec.sample_rate, rec.sources["sample_rate"]), (2048000, "guess"), name)

    def test_nonsense_sigmf_offsets_are_survived(self):
        import json
        synth.write_sigmf(self.p("neg"), self.iq, "cu8", RATE, 0)
        meta = json.loads(synth.sigmf_meta("cu8", RATE, 0))
        meta["captures"][0]["core:header_bytes"] = -4000
        meta["global"]["core:trailing_bytes"] = -4000
        put(self.p("neg.sigmf-meta"), json.dumps(meta).encode())
        rec = open_recording(self.p("neg.sigmf-meta"))
        self.assertEqual(len(rec.read(0, rec.n_samples)), N)


if __name__ == "__main__":
    unittest.main()
