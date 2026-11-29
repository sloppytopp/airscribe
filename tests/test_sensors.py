import os
import shutil
import tempfile
import unittest
from unittest import mock

from airscribe.decoders.sensors import SensorDecoder
from airscribe.analyze import analyze
from tests import synth
from tests.helpers import make_rec, context


@unittest.skipUnless(shutil.which("rtl_433"), "rtl_433 not installed")
class SensorTest(unittest.TestCase):
    def test_weather_sensor(self):
        for rate, fmt in ((250000, "cu8"), (2_048_000, "cs8")):
            rec, d = make_rec(self, synth.nexus_sensor(rate), rate, 433.92e6, fmt)
            out = SensorDecoder().run(context(rec, d, analyze(rec).signals))
            nexus = [r for r in out if "Nexus" in r.title]
            self.assertEqual(len(nexus), 1, [r.title for r in out])
            self.assertEqual(nexus[0].status, "decoded")
            self.assertIn("23.1", nexus[0].text)
            self.assertIn("48", nexus[0].text)
            heard = nexus[0].table["rows"][0][-1]
            self.assertEqual(heard, 1, "one transmission heard twice must count once")

    def test_sensor_beside_stronger_steady_signals(self):
        rate = 250000
        iq = synth.nexus_sensor(rate, offset=95000) * 0.5
        n = len(iq)
        iq = iq + synth.tone(n, rate, 40000, 0.25) + synth.tone(n, rate, -85000, 0.2)
        rec, d = make_rec(self, iq, rate, 433.92e6, "cu8")
        out = SensorDecoder().run(context(rec, d, analyze(rec).signals))
        self.assertEqual([r for r in out if "Nexus" in r.title].__len__(), 1, [r.title for r in out])

    def test_noise_gives_nothing(self):
        rec, d = make_rec(self, synth.noise(500000, 0.2), 250000, 433.92e6, "cu8")
        self.assertEqual(SensorDecoder().run(context(rec, d)), [])

    def test_two_passes_hearing_the_same_packet_count_once(self):
        class Twice(SensorDecoder):
            calls = 0

            def _feed(self, blocks, rate, freq):
                Twice.calls += 1
                late = {1: "@0.104s", 2: "@0.116s"}.get(Twice.calls, "@5.000s")
                return [{"model": "X", "id": 1, "temp": 2, "time": late}]

        rec, d = make_rec(self, synth.nexus_sensor(250000), 250000)
        out = Twice().run(context(rec, d))
        self.assertGreaterEqual(Twice.calls, 2)
        times = {1: 1, 2: 1}.get(Twice.calls, 2)
        self.assertEqual(out[0].table["rows"][0][-1], times)

    def test_personal_rtl_433_settings_are_ignored(self):
        # a person's own config could send readings over the network
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        folder = os.path.join(home.name, ".config", "rtl_433")
        os.makedirs(folder)
        extra = os.path.join(home.name, "leaked.json")
        with open(os.path.join(folder, "rtl_433.conf"), "w") as f:
            f.write(f"output json:{extra}\n")
        rec, d = make_rec(self, synth.nexus_sensor(250000), 250000)
        with mock.patch.dict(os.environ, {"HOME": home.name, "XDG_CONFIG_HOME": os.path.join(home.name, ".config")}):
            SensorDecoder().run(context(rec, d))
        self.assertFalse(os.path.exists(extra))

    def test_missing_program_is_explained(self):
        rec, _ = make_rec(self, synth.noise(1000), 250000)
        self.assertIn("not installed", SensorDecoder(program="no-such-program").check(rec))
