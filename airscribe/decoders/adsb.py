"""Aircraft position reports (ADS-B, 1090 MHz extended squitter)."""
import math

import numpy as np

from .base import Decoder, Result

CHARS = "?ABCDEFGHIJKLMNOPQRSTUVWXYZ????? ???????????????0123456789??????"


def _table():
    out = []
    for i in range(256):
        c = i << 16
        for _ in range(8):
            c = ((c << 1) ^ (0x1FFF409 if c & 0x800000 else 0)) & 0xFFFFFF
        out.append(c)
    return np.array(out, np.int64)


CRC = _table()


def checksums(frames):
    """Remainder for each 14-byte row; zero means the message arrived intact."""
    crc = np.zeros(len(frames), np.int64)
    for i in range(11):
        crc = ((crc << 8) ^ CRC[((crc >> 16) ^ frames[:, i]) & 0xFF]) & 0xFFFFFF
    tail = (frames[:, 11].astype(np.int64) << 16) | (frames[:, 12].astype(np.int64) << 8) | frames[:, 13]
    return crc ^ tail


def valid(msg):
    frame = np.frombuffer(msg, np.uint8)[None, :]
    return (len(msg) == 14 and msg[0] >> 3 in (17, 18) and any(msg[1:4])
            and int(checksums(frame)[0]) == 0)


def parse(msg):
    icao = msg[1:4].hex().upper()
    me = int.from_bytes(msg[4:11], "big")
    tc = me >> 51
    out = {"icao": icao, "type": tc}
    if 1 <= tc <= 4:
        out["callsign"] = "".join(CHARS[(me >> (42 - 6 * i)) & 63] for i in range(8)).strip("? ")
    elif 9 <= tc <= 18 or 20 <= tc <= 22:
        ac = (me >> 36) & 0xFFF
        if tc <= 18 and ac & 0x10:
            out["altitude_ft"] = ((((ac & 0xFE0) >> 1) | (ac & 0xF)) * 25) - 1000
        out["cpr"] = ((me >> 34) & 1, ((me >> 17) & 0x1FFFF) / 131072, (me & 0x1FFFF) / 131072)
    elif tc == 19 and (me >> 48) & 7 in (1, 2):
        scale = 4 if (me >> 48) & 7 == 2 else 1
        ew, ns = (me >> 32) & 1023, (me >> 21) & 1023
        if ew and ns:
            vx = (ew - 1) * scale * (-1 if (me >> 42) & 1 else 1)
            vy = (ns - 1) * scale * (-1 if (me >> 31) & 1 else 1)
            out["speed_kt"] = int(math.hypot(vx, vy))
            out["heading"] = round(math.degrees(math.atan2(vx, vy)) % 360, 1)
        vr = (me >> 10) & 511
        if vr:
            out["climb_fpm"] = (vr - 1) * 64 * (-1 if (me >> 19) & 1 else 1)
    return out


def _zones(lat):
    lat = abs(lat)
    if lat >= 87:
        return 2 if lat == 87 else 1
    inner = 1 - (1 - math.cos(math.pi / 30)) / math.cos(math.radians(lat)) ** 2
    return 59 if lat == 0 else int(2 * math.pi / math.acos(max(-1, min(1, inner))))


def position(even, odd, newest):
    """Global position from one even and one odd report. None if they disagree."""
    j = math.floor(59 * even[0] - 60 * odd[0] + 0.5)
    lats = [360 / 60 * (j % 60 + even[0]), 360 / 59 * (j % 59 + odd[0])]
    lats = [v - 360 if v >= 270 else v for v in lats]
    if _zones(lats[0]) != _zones(lats[1]) or not all(-90 <= v <= 90 for v in lats):
        return None
    lat = lats[newest]
    nl = _zones(lat)
    m = math.floor(even[1] * (nl - 1) - odd[1] * nl + 0.5)
    n = max(nl - newest, 1)
    lon = 360 / n * (m % n + (odd if newest else even)[1])
    return lat, lon - 360 if lon >= 180 else lon


class Aircraft:
    def __init__(self):
        self.planes = {}

    def add(self, hexmsg, t):
        info = parse(bytes.fromhex(hexmsg))
        p = self.planes.setdefault(info["icao"], {"messages": 0, "first": t, "frames": {}, "track": []})
        p["messages"] += 1
        for k in ("callsign", "altitude_ft", "speed_kt", "heading", "climb_fpm"):
            if info.get(k) not in (None, ""):
                p[k] = info[k]
        if "cpr" in info:
            odd, lat, lon = info["cpr"]
            p["frames"][odd] = (t, (lat, lon))
            other = p["frames"].get(1 - odd)
            if other and abs(t - other[0]) <= 10:
                got = position(p["frames"][0][1], p["frames"][1][1], odd)
                if got:
                    p["lat"], p["lon"] = got
                    p["track"].append((round(t, 2), round(got[0], 5), round(got[1], 5)))


def find_messages(mag, rate):
    """All intact messages in a stretch of signal strength. Returns [(sample, bytes)]."""
    found = []
    step = rate / 2e6
    bit_offsets = 16 + 2 * np.arange(112)
    for phase in (0.0, 0.25, 0.5, 0.75):
        count = int((len(mag) - 1) / step - phase)
        if count < 241:
            continue
        m = np.interp((np.arange(count) + phase) * step, np.arange(len(mag)), mag).astype(np.float32)
        n = count - 240
        s = [m[i: i + n] for i in range(16)]
        hit = ((s[0] > s[1]) & (s[2] > s[1]) & (s[2] > s[3]) & (s[7] > s[6]) & (s[7] > s[8])
               & (s[9] > s[8]) & (s[9] > s[10]))
        high = (s[0] + s[2] + s[7] + s[9]) / 4
        low = (s[4] + s[5] + s[11] + s[12] + s[13] + s[14]) / 6
        starts = np.flatnonzero(hit & (high > 2 * low))
        for i in range(0, len(starts), 4096):
            part = starts[i: i + 4096]
            at = part[:, None] + bit_offsets
            frames = np.packbits(m[at] > m[at + 1], axis=1)
            ok = np.isin(frames[:, 0] >> 3, (17, 18)) & (frames[:, 1:4].max(axis=1) > 0)
            ok[ok] = checksums(frames[ok]) == 0
            found += [(int((a + phase) * step), frames[k].tobytes()) for k, a in zip(np.flatnonzero(ok), part[ok])]
    found.sort()
    out, last = [], {}
    for at, msg in found:
        if at - last.get(msg, -1e18) > rate * 0.0001:
            out.append((at, msg))
        last[msg] = at
    return out


class AdsbDecoder(Decoder):
    key = "adsb"
    label = "Aircraft (ADS-B)"
    hint = "Flights, altitude, position and speed from 1090 MHz"

    def check(self, rec):
        if rec.sample_rate < 2e6:
            return "Needs 2 million samples per second or more."
        if rec.center_freq is not None and abs(rec.center_freq - 1090e6) > max(rec.sample_rate / 2 - 0.8e6, 0.25e6):
            return f"Aircraft transmit on 1090 MHz; this was recorded at {rec.center_freq / 1e6:.3f} MHz."
        return None

    def run(self, ctx):
        rec = ctx.rec
        size, overlap = 1 << 20, int(rec.sample_rate * 130e-6)
        planes, messages = Aircraft(), []
        for start in range(0, rec.n_samples, size):
            x = rec.read(start, size + overlap)
            mag = np.abs(x - x.mean()).astype(np.float32)
            for at, msg in find_messages(mag, rec.sample_rate):
                if at < size:
                    t = (start + at) / rec.sample_rate
                    planes.add(msg.hex().upper(), t)
                    messages.append((round(t, 4), msg.hex().upper()))
            ctx.progress(min(1.0, (start + size) / rec.n_samples))
        if not planes.planes:
            return []
        columns = ["ICAO", "call sign", "altitude ft", "latitude", "longitude", "speed kt", "heading",
                   "climb ft/min", "messages", "first heard s"]
        rows = []
        for icao, p in sorted(planes.planes.items(), key=lambda kv: kv[1]["first"]):
            rows.append([icao, p.get("callsign", ""), p.get("altitude_ft", ""),
                         round(p["lat"], 4) if "lat" in p else "", round(p["lon"], 4) if "lon" in p else "",
                         p.get("speed_kt", ""), p.get("heading", ""), p.get("climb_fpm", ""),
                         p["messages"], round(p["first"], 2)])
        with open(f"{ctx.outdir}/aircraft_messages.txt", "w") as f:
            f.writelines(f"{t}\t*{m};\n" for t, m in messages)
        return [Result(self.key, f"Aircraft heard: {len(rows)}", "decoded", 1090e6, messages[0][0],
                       f"{len(messages)} messages passed their checksum.", {"columns": columns, "rows": rows})]
