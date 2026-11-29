# AirScribe

Open or record RTL-SDR IQ data, press **Decode**, get one report.

## Start

```bash
./airscribe.sh
```

Your browser opens. If it does not, open the address printed in the terminal.
Results and recordings are saved in `~/AirScribe/`.

From the command line:

```bash
./airscribe.sh decode myfile.sigmf-meta --out results
```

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

## Not yet

Continuous live listening, digital TV, encrypted signals, AIS, pagers, FM
station text and stereo, Morse, weather-satellite pictures.

## Tests

```bash
python3 -m unittest discover -s tests -t .
```

Laws on receiving and sharing radio messages differ between countries.
