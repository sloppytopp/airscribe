# AirScribe (working name): design, version 1

Date: 2026-11-28. Status: approved, built and tried on live dongle recordings.

## Why

Decoding RTL-SDR data asks too much of a newcomer: file formats, sample rates,
modulation types, and a different program for each signal. We want our own tool
that does that understanding itself and shows the results in plain language.

## Goals

1. Open a recording (or record from the dongle), press one button, get results.
2. Settings fill themselves in whenever the data says what they are.
3. Tick boxes choose what to decode. Sensible ones are already ticked.
4. One report holds everything found: audio, pictures, messages, readings.
5. It looks good enough that SDR fans want to show it to each other.

## Non-goals (version 1)

- Continuous live listening and tuning. Version 1 records, then decodes.
- Digital TV (DVB-T, ATSC) or any video. The dongle captures about 2.4 MHz,
  too narrow for those. Rough analog video may be looked at later.
- Breaking or bypassing encryption.
- Windows and macOS packaging. Linux comes first.

## Anti-goals

- Presenting noise or a guess as a decoded result.
- Needing DSP knowledge to get the first result.
- Sending recordings or results anywhere off the computer.

## Constraints

- This computer: Linux, Python 3.12, NumPy, SciPy, `rtl_sdr`, `rtl_433`.
- Version 1 requires no new installs. If `rtl_sdr` or `rtl_433` is absent, the
  matching feature is switched off with a plain explanation.
- Recordings can be many gigabytes, so files are processed in chunks.
- Laws about receiving and sharing radio messages differ by country. The app
  says so once.

## Approaches

| Approach | Good | Bad |
|---|---|---|
| **A. Local app shown in the browser** (my pick) | Rich visuals; the report uses the same look; reuses `rtl_433`'s sensor decoders | Needs Python on the computer |
| B. A single web page, no install | Easiest to share | Every decoder rewritten in JavaScript; slower on large files; live dongle only in some browsers |
| C. Native desktop window (Qt) | Feels like a normal program | More work to look good; harder to share |

A is picked because it gets the most decoding working soonest. Choice is open
until you approve this document.

## What you see

```
+----------------------------------------------------------------------+
| AirScribe     [ Open recording ]   [ Record from dongle ]            |
+----------------------+-----------------------------------------------+
| File: kitchen.cu8    |  Waterfall, with each found signal boxed      |
| Rate: 2.048 Msps  ok |    [1]            [2]        [3]              |
| Freq: 433.92 MHz  ok |   ░░▓▓░░░░░░░░░░░░█░░░░░░░░░▒▒▒░░░░           |
|                      +-----------------------------------------------+
| Decode:              |  1  Weather sensor   "23.1 °C, 48 %"  checked |
| [x] Voice and music  |  2  Narrowband FM    > play audio     guess   |
| [x] Sensors, remotes |  3  Digital, unknown  not decoded             |
| [x] Aircraft         |                                               |
| [x] APRS packets     |                      [ Save report ]          |
| [x] SSTV pictures    |                                               |
|      [ DECODE ]      |                                               |
+----------------------+-----------------------------------------------+
```
(Values above are illustrations.)

## How it works

### Input
- Raw IQ: `.cu8 .cs8 .cs16 .cf32 .cfile`, plus `.bin .raw .dat .iq`.
- Two-channel IQ `.wav` (8-bit, 16-bit, float).
- SigMF: `.sigmf-meta` with `.sigmf-data`, or a `.sigmf` archive.
  Data types: `cu8`, `ci8`, `ci16_le`, `cf32_le`.
- Sample rate and frequency come from SigMF, then the WAV header (rate), then
  the file name (GQRX, SDR#, `rtl_433` styles). Anything still unknown is asked
  for, with a suggestion (2.048 Msps). A guessed format is labelled as a guess
  and can be changed.
- Record from dongle: frequency preset or typed value, length, gain. Saved as
  SigMF. If another program holds the dongle, say so in plain words.

### Finding signals
A waterfall and spectrum over the whole file, a noise floor, and a list of
signals above it: frequency, width, strength, start and end time, likely type.
Types are guesses and are labelled that way. You can also box a signal by hand
and pick how to decode it.

### Decoders in version 1

| Tick box | Output | Built from | Counts as decoded when |
|---|---|---|---|
| Voice and music: FM broadcast, narrow FM, AM, USB, LSB | WAV audio | own code | always labelled "audio", never "verified" |
| Sensors and remotes | readings table | `rtl_433` | `rtl_433` reports it |
| Aircraft (ADS-B, 1090 MHz, 2 Msps or more) | flights, altitude, position, speed | own code | checksum passes |
| APRS packets | call signs, messages, positions | own code | checksum passes |
| SSTV pictures (Martin M1, Scottie S1) | PNG image | own code | sync pattern found; marked partial if cut off |

A box that cannot apply to this recording (wrong frequency or too slow a
sample rate) is greyed out with the reason. Each decoder is a separate module
with the same interface, so new ones can be added without touching the rest.

### Report
One self-contained HTML file: recording details, waterfall, signal table,
playable audio, pictures, messages and readings. It prints cleanly to PDF.
Raw results are also saved as JSON, WAV and PNG. Very long audio is trimmed in
the HTML (the full WAV is kept) and the report says so.

### Safety and errors
The app listens only on this computer and requires a per-launch token. A
decoder that fails shows its error and the others carry on. "Nothing found" is
a normal result and is shown with what was tried.

## Done means

- Each decoder recovers known content from a generated test recording.
- Each input format opens in a test.
- Pure noise produces no "decoded" results.
- A real recording from this dongle is opened, decoded and reported. Signals
  not heard here (aircraft, APRS, SSTV may not be) are listed as tested only
  with generated recordings.

## Later

AIS ships, pagers, FM station text (RDS) and stereo, Morse, Meteor weather
satellite images, continuous live mode, plug-ins for other decoder programs.

## Left to the builder (my calls)

Name, visual design, file picker, signal-guessing method, DSP details, chunk
size, internal code layout. No web frameworks: Python's built-in server and
plain HTML and JavaScript.
