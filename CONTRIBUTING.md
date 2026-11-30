# Contributing

Bug reports, test recordings you are allowed to share, plugins and code are welcome.

## Report a problem

Open an issue with: what you ran, what you expected, what happened, your dongle
and antenna, and the report if you can share it.

**Never attach** recordings or reports containing other people's messages,
emergency-service audio, or your exact location.

## Change the code

```bash
python3 -m unittest discover -s tests -t .
```

- Add a test that fails without your change.
- A result is called **decoded** only when the content passes its own check.
  Guesses are labelled as guesses.
- Text received over the air is untrusted: escape it.

Many new decoders need no code at all: see [docs/plugins.md](docs/plugins.md).

## What we do not accept

Breaking or bypassing encryption, or decoders for messages that are unlawful to
intercept where most users are, such as pagers.

## Contributor terms

AirScribe is GPL-3.0. The owner also uses its code in a paid product,
AirScribe-XR, under different terms. So by submitting a contribution you agree
that:

1. you wrote it, or have the right to submit it;
2. it is licensed to everyone under GPL-3.0; and
3. you also give Ryan Davis a permanent, worldwide, royalty-free right to use,
   change, sublicense and relicense it, including in paid and closed products.

You keep your own copyright. If you do not agree, please do not submit code.
Confirm by writing "I agree to the contributor terms" in your pull request.
