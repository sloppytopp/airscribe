import unittest

from airscribe.decoders import adsb
from tests import synth
from tests.helpers import make_rec, context

IDENT = "8D4840D6202CC371C32CE0576098"
EVEN = "8D40621D58C382D690C8AC2863A7"
ODD = "8D40621D58C386435CC412692AD6"
SPEED = "8D485020994409940838175B284F"


class AdsbTest(unittest.TestCase):
    def test_published_messages(self):
        self.assertTrue(adsb.valid(bytes.fromhex(IDENT)))
        self.assertEqual(adsb.parse(bytes.fromhex(IDENT))["callsign"], "KLM1023")
        table = adsb.Aircraft()
        table.add(ODD, 1.0)
        table.add(EVEN, 2.0)
        a = table.planes["40621D"]
        self.assertAlmostEqual(a["lat"], 52.2572, 4)
        self.assertAlmostEqual(a["lon"], 3.9194, 4)
        self.assertEqual(a["altitude_ft"], 38000)
        v = adsb.parse(bytes.fromhex(SPEED))
        self.assertEqual(v["speed_kt"], 159)
        self.assertAlmostEqual(v["heading"], 182.9, 1)
        self.assertEqual(v["climb_fpm"], -832)

    def test_off_air_at_two_rates(self):
        for rate in (2_000_000, 2_400_000):
            iq = synth.adsb([IDENT, EVEN, ODD, SPEED], rate)
            rec, d = make_rec(self, iq, rate, 1090e6, "cu8")
            out = adsb.AdsbDecoder().run(context(rec, d))
            self.assertEqual(len(out), 1, rate)
            self.assertEqual(out[0].status, "decoded")
            rows = {r[0]: r for r in out[0].table["rows"]}
            self.assertEqual(set(rows), {"4840D6", "40621D", "485020"}, rate)
            self.assertEqual(rows["4840D6"][1], "KLM1023")

    def test_corrupted_message_rejected(self):
        bad = IDENT[:12] + "00" + IDENT[14:]
        self.assertFalse(adsb.valid(bytes.fromhex(bad)))
        rec, d = make_rec(self, synth.adsb([bad], 2_000_000), 2_000_000, 1090e6, "cu8")
        self.assertEqual(adsb.AdsbDecoder().run(context(rec, d)), [])

    def test_noise_gives_nothing(self):
        rec, d = make_rec(self, synth.noise(8_000_000, 0.3, 9), 2_000_000, 1090e6, "cu8")
        self.assertEqual(adsb.AdsbDecoder().run(context(rec, d)), [])

    def test_when_it_cannot_apply(self):
        rec, _ = make_rec(self, synth.noise(1000), 250000)
        self.assertIn("2 million", adsb.AdsbDecoder().check(rec))
        rec, _ = make_rec(self, synth.noise(1000), 2_000_000, 433.92e6)
        self.assertIn("1090", adsb.AdsbDecoder().check(rec))
        rec, _ = make_rec(self, synth.noise(1000), 2_000_000)
        self.assertIsNone(adsb.AdsbDecoder().check(rec))
