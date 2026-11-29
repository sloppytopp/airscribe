import unittest
from unittest import mock

from airscribe.decoders import aprs
from airscribe.decoders.aprs import AprsDecoder
from tests import synth
from tests.helpers import make_rec, context, signal

POSITION = "!4903.50N/07201.75W-Test station"
MESSAGE = ":N0CALL   :hello <script>alert(1)</script>"
RATE = 250000


class AprsTest(unittest.TestCase):
    def run_frames(self, frames, offset=40000, noise=0.02, also=()):
        audio = synth.afsk(frames)
        up = synth.np.interp(synth.np.arange(int(len(audio) * RATE / 48000)) * 48000 / RATE,
                             synth.np.arange(len(audio)), audio)
        iq = synth.fm(up, RATE, offset, 3000)
        iq = iq + synth.noise(len(iq), noise)
        rec, d = make_rec(self, iq, RATE)
        signals = [signal(o, 14000) for o in (offset, *also)]
        return AprsDecoder().run(context(rec, d, signals))

    def test_packets(self):
        frames = [synth.ax25_frame("W1AW-9", "APRS", POSITION), synth.ax25_frame("G4ABC", "APZ001", MESSAGE)]
        out = self.run_frames(frames, noise=0.08)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].status, "decoded")
        cols = out[0].table["columns"]
        a, b = [dict(zip(cols, r)) for r in out[0].table["rows"]]
        self.assertEqual((a["from"], a["to"], a["via"]), ("W1AW-9", "APRS", "WIDE1-1"))
        self.assertAlmostEqual(a["latitude"], 49.0583, 3)
        self.assertAlmostEqual(a["longitude"], -72.0292, 3)
        self.assertEqual(a["text"], POSITION)
        self.assertEqual(b["type"], "message to N0CALL")
        self.assertEqual(b["text"], MESSAGE)

    def test_one_packet_heard_on_two_nearby_tunings_counts_once(self):
        frame = synth.ax25_frame("W1AW", "APRS", POSITION)
        rec, d = make_rec(self, synth.noise(RATE, 0.05), RATE)
        with mock.patch.object(aprs, "demodulate", return_value=[(1000, frame)]) as heard:
            out = AprsDecoder().run(context(rec, d, [signal(40000, 14000), signal(47000, 14000)]))
        self.assertEqual(heard.call_count, 2)
        self.assertEqual(len(out[0].table["rows"]), 1)

    def test_bad_checksum_gives_nothing(self):
        self.assertEqual(self.run_frames([synth.ax25_frame("W1AW", "APRS", POSITION, corrupt=True)]), [])

    def test_noise_gives_nothing(self):
        rec, d = make_rec(self, synth.noise(20 * RATE, 0.3, 5), RATE)
        self.assertEqual(AprsDecoder().run(context(rec, d, [signal(0, 14000)])), [])
