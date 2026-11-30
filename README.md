<p align="center">
  <img src="docs/logo.jpg" alt="AirScribe, RTL-SDR decoder" width="100%">
</p>

# AirScribe

Open or record RTL-SDR IQ data, press **Decode**, get one report.

## Results on real hardware

One RTL-SDR dongle (Realtek RTL2838), 29 November 2026. One place, one day:
yours will differ.

| What | Result |
|---|---|
| Aircraft (ADS-B) | **94 different aircraft**, 61 with positions, from about 6 minutes of 1090 MHz recording spread over an hour* |
| Weather sensor (433.92 MHz) | an Acurite 3-in-1 station heard in all 13 one-minute recordings of that hour* |
| FM broadcast | station audio |
| APRS packets | none heard yet; tested only with generated signals |
| SSTV pictures | tested only with generated signals |
| Weather and emergency alerts | tested only with a generated signal |

\* Measured with scheduled recordings made by AirScribe-XR, which uses the same
decoders. This is a first release. Linux only.

## Get it

```bash
git clone https://github.com/sloppytopp/airscribe.git
```

## Start

```bash
cd airscribe
```

```bash
./airscribe.sh
```

Your browser opens. If it does not, open the address printed in the terminal.
Results and recordings are saved in `~/AirScribe/`.

## Try it without a dongle

```bash
./airscribe.sh --demo
```

It generates a few signals, decodes them and opens the reports. Everything in
the demo is marked as generated.

## From the command line

Record a frequency and get a report in one step:

```bash
./airscribe.sh scan 433.92M --seconds 60
```

Decode a recording you already have:

```bash
./airscribe.sh decode myfile.sigmf-meta --out results
```

## AirScribe-XR (coming soon)

AirScribe decodes what you record while you are there. **AirScribe-XR**, the
paid version in the works, keeps listening while you are away:

- takes turns between bands on a schedule with one dongle
- keeps a history and marks what is new
- gives you one summary of everything heard

It is not on sale yet. Watch this repository for news.

## Needs

Python 3.10 or newer with NumPy, SciPy and Pillow. Recording needs `rtl_sdr`;
sensors and remotes need `rtl_433`. A missing program only switches off its own
feature.

## What it opens

Raw IQ (`.cu8 .cs8 .cs16 .cf32 .cfile .bin .raw .dat .iq`), two-channel IQ WAV,
SigMF (`.sigmf-meta` + `.sigmf-data`, or `.sigmf`). GQRX, SDR# and rtl_433 file
names supply frequency and sample rate. A guessed setting is labelled.

## What it decodes

| Decoder | Result |
|---|---|
| Voice and music: broadcast FM, narrow FM, AM, sideband | sound files |
| Sensors and remotes (through `rtl_433`) | readings |
| Aircraft, ADS-B at 1090 MHz | call sign, altitude, position, speed |
| APRS 1200 baud | packets, positions, messages |
| SSTV Martin M1 and Scottie S1 | pictures |

**decoded** means the content passed that signal's own check. **partial** means
some is missing or weak. **audio** is sound as received. Signal types in the
list are guesses.

## Speed

At the dongle's full rate (2.4 million samples per second), aircraft decoding is
quicker than real time. Searching many narrow signals for packets and pictures
can take two to three times the length of the recording.

## Plugins

More decoders can be added as folders; see [docs/plugins.md](docs/plugins.md).
One is included: weather and emergency alerts on 162.400 to 162.550 MHz, which
needs `multimon-ng`.

## Not yet

Live listening, digital TV, encrypted signals, AIS, pagers, FM station text and
stereo, Morse, weather satellite pictures. See the [roadmap](ROADMAP.md) and
[how to contribute](CONTRIBUTING.md).

## Tests

```bash
python3 -m unittest discover -s tests -t .
```


## License

Copyright (C) 2026 Ryan Davis

AirScribe is free software under the GNU General Public License, version 3. See
[LICENSE](LICENSE). It comes with no warranty. It runs `rtl_433` and `rtl_sdr`,
which are separate programs with their own licenses.

Laws on receiving and sharing radio messages differ between countries.
