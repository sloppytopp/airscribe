# Plugins

A plugin adds a decoder without changing AirScribe. Make a folder in
`~/.airscribe/plugins/` holding a `plugin.json`, then restart. The shipped
example is `airscribe/shipped_plugins/weather_alerts/`.

**A plugin runs a program on your computer. Only add plugins you trust.**

| Setting | Meaning |
|---|---|
| `key` | short unique name: lower-case letters, digits, `_` |
| `label`, `hint` | shown next to the tick box |
| `program` | the program to run: found on your PATH or in `~/airscribe-decoders/prefix/bin` |
| `install` | how to get it, shown when it is missing |
| `input` | `fm-audio` (16-bit mono sound) or `iq-cu8` (raw samples) |
| `rate` | samples per second the program wants |
| `format` | `raw` or `wav`, for `fm-audio` |
| `channel_width` | width in Hz of the channel cut out for it |
| `frequencies` | optional list of `[low, high]` in Hz |
| `command` | list of words; `{input}` and `{outdir}` are filled in. No shell is used |
| `output.lines` | list of `{"match": pattern}`; named groups become table columns |
| `output.audio` | pattern for sound files written to `{outdir}`, such as `*.wav` |
| `output.encrypted` | pattern meaning the call is encrypted; its sound is never kept |
| `timeout` | optional seconds before the program is stopped |

Signals are cut out one at a time (at most six per recording).
