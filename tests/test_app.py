import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest

import numpy as np

from airscribe import engine, record
from airscribe.analyze import analyze
from airscribe.decoders.base import Decoder
from airscribe.iqsource import open_recording
from airscribe.server import make_server
from tests import synth

RATE = 250000
HOSTILE = ":N0CALL   :<script>alert('x')</script>"


def mixed(folder, name="mix.cs16"):
    audio = synth.afsk([synth.ax25_frame("W1AW-9", "APRS", HOSTILE)], gap=1.0)
    n = int(len(audio) * RATE / 48000)
    up = np.interp(np.arange(n) * 48000 / RATE, np.arange(len(audio)), audio)
    iq = synth.fm(up, RATE, 40000, 3000, 0.3) + synth.am(synth.audio_tone(n, RATE), RATE, -60000, 0.2)
    return synth.write_raw(os.path.join(folder, name), iq + synth.noise(n, 0.02), "cs16")


class Broken(Decoder):
    key, label = "broken", "Broken one"

    def run(self, ctx):
        raise ValueError("boom")


def temp(case):
    t = tempfile.TemporaryDirectory()
    case.addCleanup(t.cleanup)
    return t.name


class EngineTest(unittest.TestCase):
    def test_full_run_report_and_escaping(self):
        d = temp(self)
        rec = open_recording(mixed(d, "<b>x.cs16"), {"sample_rate": RATE})
        out = os.path.join(d, "out")
        s = engine.run(rec, analyze(rec), out, ["audio", "aprs", "sstv", "adsb"], {})
        for f in ("report.html", "results.json", "waterfall.png"):
            self.assertTrue(os.path.getsize(os.path.join(out, f)) > 0, f)
        with open(os.path.join(out, "report.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>x", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("data:audio/wav;base64,", html)
        self.assertIn("data:image/png;base64,", html)
        tried = {t["key"]: t for t in s["tried"]}
        self.assertEqual(tried["aprs"]["state"], "ran")
        self.assertEqual(tried["adsb"]["state"], "skipped")
        self.assertEqual(tried["sensors"]["state"], "not ticked")
        self.assertEqual(sum(r["decoder"] == "aprs" for r in s["results"]), 1)

    def test_one_failure_does_not_stop_the_rest(self):
        d = temp(self)
        rec = open_recording(mixed(d), {"sample_rate": RATE})
        from airscribe.decoders import REGISTRY
        s = engine.run(rec, analyze(rec), d + "/o", ["broken", "aprs"], {}, registry=[Broken()] + REGISTRY)
        tried = {t["key"]: t for t in s["tried"]}
        self.assertEqual(tried["broken"]["state"], "failed")
        self.assertIn("boom", tried["broken"]["detail"])
        self.assertEqual(len(s["results"]), 1)

    def test_hand_boxed_signal_and_bad_box(self):
        d = temp(self)
        rec = open_recording(mixed(d), {"sample_rate": RATE})
        box = {"offset": -60000, "width": 8000, "mode": "am"}
        s = engine.run(rec, analyze(rec), d + "/o", ["audio"],
                       {"manual": [box, {"offset": 9e9, "width": -1, "mode": "zzz"}], "manual_only": True})
        self.assertEqual(len(s["results"]), 1)
        self.assertIn("AM", s["results"][0]["title"])
        self.assertTrue(any("box" in n.lower() for n in s["notes"]))

    def test_nothing_found_still_reports(self):
        d = temp(self)
        rec = open_recording(synth.write_raw(d + "/n.cu8", synth.noise(RATE, 0.05), "cu8"), {"sample_rate": RATE})
        s = engine.run(rec, analyze(rec), d + "/o", ["audio", "aprs"], {})
        self.assertEqual(s["results"], [])
        with open(d + "/o/report.html", encoding="utf-8") as f:
            self.assertIn("Nothing was decoded", f.read())


class RecordTest(unittest.TestCase):
    def fake(self, body):
        d = temp(self)
        p = os.path.join(d, "rtl_sdr")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, stat.S_IRWXU)
        return p, d

    def test_plain_words_for_common_problems(self):
        for text, expect in (("usb_claim_interface error -6", "another program"),
                             ("No supported devices found.", "plugged in"),
                             ("usb_open error -3", "permission")):
            p, d = self.fake(f"echo '{text}' >&2; exit 1")
            with self.assertRaisesRegex(record.RecordError, expect):
                record.record(100e6, 1024000, 1, "auto", d, program=p)
            self.assertEqual([f for f in os.listdir(d) if "sigmf" in f], [])

    def test_good_recording_opens(self):
        p, d = self.fake('for last; do :; done; head -c 2048000 /dev/urandom > "$last"')
        meta = record.record(100e6, 1024000, 1, "28", d, program=p)
        rec = open_recording(meta)
        self.assertEqual((rec.sample_rate, rec.center_freq, rec.n_samples), (1024000, 100e6 - 128000, 1024000))

    def test_bad_settings(self):
        for args in ((1e3, 1024000, 1), (100e6, 500000, 1), (100e6, 1024000, 0), (float("nan"), 1024000, 1)):
            with self.assertRaises(record.RecordError):
                record.record(*args, "auto", "/tmp")


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.d = temp(self)
        self.server, self.token = make_server(0, os.path.join(self.d, "home"))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, token=True, host=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = dict(headers or {})
        if token:
            h["X-Token"] = self.token
        if host:
            h["Host"] = host
        if body is not None:
            h.setdefault("Content-Type", "application/json")
            body = json.dumps(body)
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def wait(self):
        for _ in range(600):
            s = json.loads(self.call("GET", "/api/status")[1])
            if not s["busy"]:
                return s
            time.sleep(0.1)
        self.fail("job did not finish")

    def test_locked_down(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/api/status", token=False)[0], 403)
        self.assertEqual(self.call("GET", "/api/status?t=wrong", token=False)[0], 403)
        self.assertEqual(self.call("GET", "/api/status", host="evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/", host="evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/api/open", {"path": "x"}, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.call("GET", "/../iqsource.py")[0], 404)

    def test_open_decode_report(self):
        path = mixed(self.d)
        self.assertEqual(self.call("POST", "/api/open", {"path": path, "overrides": {"sample_rate": RATE}})[0], 202)
        s = self.wait()
        self.assertIsNone(s["error"])
        self.assertEqual(s["recording"]["sample_rate"], RATE)
        self.assertTrue(s["signals"])
        self.assertTrue(s["checks"]["adsb"])
        self.assertEqual(self.call("GET", "/api/waterfall")[1][:4], b"\x89PNG")
        self.assertEqual(self.call("POST", "/api/decode", {"enabled": ["audio", "aprs"], "options": {}})[0], 202)
        s = self.wait()
        self.assertIsNone(s["error"])
        name = next(r["files"][0]["name"] for r in s["session"]["results"] if r["files"])
        code, data = self.call("GET", f"/api/file?name={name}&t={self.token}", token=False,
                               headers={"Range": "bytes=0-3"})
        self.assertEqual((code, data), (206, b"RIFF"))
        self.assertEqual(self.call("GET", "/api/file?name=../../../etc/passwd")[0], 404)
        self.assertIn(b"AirScribe", self.call("GET", "/api/report")[1])

    def test_open_problem_is_reported(self):
        self.call("POST", "/api/open", {"path": self.d + "/none.cu8"})
        s = self.wait()
        self.assertIn("not found", s["error"].lower())
        code, data = self.call("GET", "/api/browse?dir=" + self.d)
        self.assertEqual(code, 200)
        self.assertIn("dirs", json.loads(data))
