import json
import os
import shutil
import stat
import tempfile
import time
import unittest
import wave
from unittest import mock

import numpy as np

from airscribe import engine, plugins
from airscribe.analyze import analyze
from tests import synth
from tests.helpers import make_rec, context, signal

RATE = 250000


class PluginTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.bin = os.path.join(self.d, "bin")
        os.mkdir(self.bin)
        patch = mock.patch.dict(os.environ, {"PATH": self.bin + os.pathsep + os.environ["PATH"]})
        patch.start()
        self.addCleanup(patch.stop)
        # real recordings always have noise; without it the signal finder sees leakage as width
        iq = synth.fm(synth.audio_tone(2 * RATE, RATE), RATE, 40000, 3000) + synth.noise(2 * RATE, 0.02)
        self.rec, self.out = make_rec(self, iq, RATE, 162.4e6)

    def program(self, body, name="fake-decoder"):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, stat.S_IRWXU)

    def plugin(self, **change):
        spec = {"key": "fake", "label": "Fake decoder", "hint": "testing", "program": "fake-decoder",
                "install": "sudo apt install fake", "input": "fm-audio", "rate": 22050, "format": "raw",
                "channel_width": 15000, "command": ["{input}"],
                "output": {"lines": [{"match": r"^MSG: (?P<message>.*)$"}]}}
        spec.update(change)
        folder = os.path.join(self.d, "plugins", spec["key"])
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "plugin.json"), "w") as f:
            json.dump(spec, f)
        found, problems = plugins.load([os.path.join(self.d, "plugins")])
        self.assertEqual(problems, [])
        return found[0]

    def run_plugin(self, p, sig=None):
        ctx = context(self.rec, self.out, [sig or signal(40000, 14000)])
        return p.run(ctx), ctx

    def test_program_gets_the_channel_as_audio_and_lines_become_results(self):
        copy = os.path.join(self.d, "heard.raw")
        self.program(f'cp "$1" "{copy}"; echo noise; echo "MSG: tornado <b>now</b>"; echo "MSG: second"')
        out, _ = self.run_plugin(self.plugin())
        self.assertEqual([(r.decoder, r.status) for r in out], [("fake", "decoded")])
        self.assertEqual(out[0].table["columns"], ["message"])
        self.assertEqual(out[0].table["rows"], [["tornado <b>now</b>"], ["second"]])
        heard = np.fromfile(copy, "<i2").astype(float)
        self.assertAlmostEqual(len(heard) / 22050, 2, delta=0.05)
        spec = np.abs(np.fft.rfft(heard[4000:36768]))
        self.assertAlmostEqual(np.argmax(spec) * 22050 / 32768, 1000, delta=3)

    def test_a_mistuned_channel_is_centred_before_the_program_hears_it(self):
        # dongles are often a few kHz off, and that upsets digital decoders
        copy = os.path.join(self.d, "heard.raw")
        self.program(f'cp "$1" "{copy}"; echo "MSG: ok"')
        self.run_plugin(self.plugin(), signal(37000, 14000))        # the signal is really at 40000
        heard = np.fromfile(copy, "<i2").astype(float) / 32767
        full_scale = 5000 / 0.7
        self.assertLess(abs(heard[4000:-4000].mean()) * full_scale, 150, "left-over tuning error in Hz")
        spec = np.abs(np.fft.rfft(heard[4000:36768]))
        self.assertAlmostEqual(np.argmax(spec) * 22050 / 32768, 1000, delta=3)

    def test_wav_input_and_iq_input(self):
        self.program('head -c 4 "$1"; echo; echo "MSG: size $(wc -c < "$1")"')
        out, _ = self.run_plugin(self.plugin(format="wav", rate=48000))
        self.assertGreater(int(out[0].table["rows"][0][0].split()[1]), 180000)
        out, _ = self.run_plugin(self.plugin(input="iq-cu8", rate=250000))
        self.assertGreater(int(out[0].table["rows"][0][0].split()[1]), 900000)

    def test_sound_files_are_collected_only_from_the_work_folder(self):
        secret = os.path.join(self.d, "secret.wav")
        with open(secret, "w") as f:
            f.write("private")
        self.program(f'echo RIFFdata > "$2/call1.wav"; ln -s "{secret}" "$2/link.wav"; echo "MSG: x"')
        p = self.plugin(command=["{input}", "{outdir}"], output={"lines": [{"match": "^MSG: (?P<m>.*)"}],
                                                                  "audio": "*.wav"})
        out, _ = self.run_plugin(p)
        names = [f["name"] for f in out[0].files]
        self.assertEqual(len(names), 1)
        with open(os.path.join(self.out, names[0])) as f:
            self.assertEqual(f.read().strip(), "RIFFdata")

    def test_quiet_sound_from_a_decoder_is_made_audible(self):
        source = os.path.join(self.d, "quiet.wav")
        with wave.open(source, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes((synth.audio_tone(8000, 8000, 500, 0.03) * 32767).astype("<i2").tobytes())
        self.program(f'cp "{source}" "$2/call.wav"; echo "MSG: x"')
        p = self.plugin(command=["{input}", "{outdir}"],
                        output={"lines": [{"match": "^MSG: (?P<m>.*)"}], "audio": "*.wav"})
        out, _ = self.run_plugin(p)
        with wave.open(os.path.join(self.out, out[0].files[0]["name"])) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (8000, 8000))
            peak = np.abs(np.frombuffer(w.readframes(8000), "<i2")).max()
        self.assertTrue(20000 < peak < 32767, peak)

    def test_encrypted_is_reported_and_never_played(self):
        self.program('echo RIFF > "$2/call.wav"; echo "TG 5 ENCRYPTED"')
        p = self.plugin(command=["{input}", "{outdir}"],
                        output={"audio": "*.wav", "encrypted": "ENCRYPTED", "lines": []})
        out, _ = self.run_plugin(p)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].files, [])
        self.assertIn("Encrypted", out[0].text)
        self.assertEqual([n for n in os.listdir(self.out) if n.endswith(".wav")], [])

    def test_nothing_found_gives_no_result(self):
        self.program('echo just chatter')
        self.assertEqual(self.run_plugin(self.plugin())[0], [])

    def test_program_built_in_the_decoders_folder_is_found(self):
        folder = os.path.join(self.d, "built")
        os.mkdir(folder)
        path = os.path.join(folder, "home-built")
        with open(path, "w") as f:
            f.write('#!/bin/sh\necho "MSG: from home build"\n')
        os.chmod(path, stat.S_IRWXU)
        p = self.plugin(program="home-built")
        self.assertIsNotNone(p.check(self.rec))
        with mock.patch.object(plugins, "EXTRA_PATH", folder):
            self.assertIsNone(p.check(self.rec))
            self.assertEqual(self.run_plugin(p)[0][0].table["rows"], [["from home build"]])

    def test_missing_program_says_how_to_get_it(self):
        reason = self.plugin(program="not-there-at-all").check(self.rec)
        self.assertIn("not-there-at-all", reason)
        self.assertIn("sudo apt install fake", reason)

    def test_crash_is_a_failure(self):
        self.program('echo "boom" >&2; exit 3')
        with self.assertRaisesRegex(RuntimeError, "boom"):
            self.run_plugin(self.plugin())

    def test_hung_program_is_stopped_with_its_children(self):
        mark = os.path.join(self.d, "pid")
        self.program(f'sleep 60 & echo $! > "{mark}"; wait')
        began = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "too long"):
            self.run_plugin(self.plugin(timeout=2))
        self.assertLess(time.monotonic() - began, 15)
        time.sleep(0.3)
        with open(mark) as f:
            pid = f.read().strip()
        state = open(f"/proc/{pid}/stat").read().split(")")[-1].split()[0] if os.path.exists(f"/proc/{pid}") else "gone"
        self.assertIn(state, ("gone", "Z"))

    def test_flood_of_output_is_stopped(self):
        self.program('while :; do echo "MSG: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"; done')
        with self.assertRaisesRegex(RuntimeError, "too much"):
            self.run_plugin(self.plugin(timeout=30))

    def test_only_frequencies_it_is_for(self):
        self.program('echo "MSG: hi"')
        elsewhere = self.plugin(frequencies=[[400e6, 500e6]])
        self.assertIn("frequencies", elsewhere.check(self.rec))
        here = self.plugin(frequencies=[[162.4e6, 162.55e6]])
        self.assertIsNone(here.check(self.rec))
        self.assertEqual(self.run_plugin(here, signal(-90000, 14000))[0], [])      # 162.31 MHz: outside
        self.assertEqual(len(self.run_plugin(here, signal(40000, 14000))[0]), 1)

    def test_a_channel_measured_just_past_the_edge_is_still_tried(self):
        # measured frequencies are a little off, and dongles drift
        self.program('echo "MSG: hi"')
        p = self.plugin(frequencies=[[162.4e6, 162.44e6]])
        for offset in (40022, 43000):
            self.assertEqual(len(self.run_plugin(p, signal(offset, 14000))[0]), 1, offset)
        self.assertEqual(self.run_plugin(p, signal(60000, 14000))[0], [])

    def test_bad_manifests_are_left_out_with_a_reason(self):
        bad = {"nojson": "{", "shell": json.dumps({"key": "a", "command": "rm -rf ~"}),
               "badkey": json.dumps({"key": "audio"}), "regex": None}
        base = os.path.join(self.d, "bad")
        self.plugin(key="good")
        good = {"key": "regex", "label": "r", "hint": "", "program": "x", "input": "fm-audio", "rate": 22050,
                "command": ["{input}"], "output": {"lines": [{"match": "("}]}}
        bad["regex"] = json.dumps(good)
        for name, text in bad.items():
            os.makedirs(os.path.join(base, name))
            with open(os.path.join(base, name, "plugin.json"), "w") as f:
                f.write(text)
        found, problems = plugins.load([base, os.path.join(self.d, "plugins"), os.path.join(self.d, "plugins")])
        self.assertEqual([p.key for p in found], ["good"])
        self.assertEqual(len(problems), len(bad) + 1)          # the repeat of "good" is also reported

    def test_plugin_results_reach_the_report_safely(self):
        self.program('echo "MSG: <script>x</script>"')
        p = self.plugin()
        from airscribe.decoders import REGISTRY
        s = engine.run(self.rec, analyze(self.rec), self.d + "/o", ["fake"], {}, registry=REGISTRY + [p])
        self.assertEqual(len(s["results"]), 1)
        with open(self.d + "/o/report.html", encoding="utf-8") as f:
            page = f.read()
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script", page)


class ShippedPluginsTest(unittest.TestCase):
    def test_every_shipped_plugin_loads(self):
        found, problems = plugins.load([plugins.BUILT_IN])
        self.assertEqual(problems, [])
        self.assertIn("weather_alerts", [p.key for p in found])

    def test_weather_alert_lines(self):
        p = next(p for p in plugins.load([plugins.BUILT_IN])[0] if p.key == "weather_alerts")
        rows = p.parse("EAS: ZCZC-WXR-TOR-039173-039051+0030-1591829-KCLE/NWS-\nEAS: NNNN\nEnabled demodulators: EAS\n")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["sender"], row["event"], row["station"]), ("WXR", "TOR", "KCLE/NWS"))

@unittest.skipUnless(shutil.which("multimon-ng"), "multimon-ng not installed")
class RealWeatherAlertTest(unittest.TestCase):
    HEADER = "ZCZC-WXR-TOR-039173-039051+0030-1591829-KCLE/NWS-"

    def decode(self, iq, rate):
        rec, out = make_rec(self, iq, rate, 162.475e6, "cu8")
        p = next(p for p in plugins.load([plugins.BUILT_IN])[0] if p.key == "weather_alerts")
        self.assertIsNone(p.check(rec))
        return p.run(context(rec, out, analyze(rec).signals))

    def test_alert_sent_over_the_air_is_read(self):
        rate = 250000
        audio = synth.same_alert(self.HEADER)
        n = int(len(audio) * rate / 48000)
        up = np.interp(np.arange(n) * 48000 / rate, np.arange(len(audio)), audio)
        iq = synth.fm(up, rate, 75000, 4000, 0.3) + synth.noise(n, 0.03)          # 162.550 MHz
        got = self.decode(iq, rate)
        self.assertEqual([r.status for r in got], ["decoded"])
        row = dict(zip(got[0].table["columns"], got[0].table["rows"][0]))
        self.assertEqual((row["sender"], row["event"], row["areas"], row["station"]),
                         ("WXR", "TOR", "039173-039051", "KCLE/NWS"))
        self.assertEqual(len(got[0].table["rows"]), 1)

    def test_voice_and_noise_raise_no_alert(self):
        rate = 250000
        iq = synth.fm(synth.audio_tone(5 * rate, rate), rate, 75000, 4000, 0.3) + synth.noise(5 * rate, 0.03)
        self.assertEqual(self.decode(iq, rate), [])
