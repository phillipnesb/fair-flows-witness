# fair-flows-witness

One command that checks the [Fair Flows](https://github.com/phillipnesb/fair-flows) library on
your own device and writes a report. One Python file, Python 3.8 or later, nothing to install.

```bash
curl -fsSL https://raw.githubusercontent.com/phillipnesb/fair-flows-witness/main/witness.py | python3 -
```

On Windows, or if you would rather read the file before running it (a good habit):

```bash
curl -fsSLO https://raw.githubusercontent.com/phillipnesb/fair-flows-witness/main/witness.py
python3 witness.py
```

It writes `witness-report/report.html` (open it in any browser), with the same content as text
and JSON beside it.

## What a run does, in five parts that are kept apart

1. **Checked.** Fetches the library at its release tag and runs the library's own `verify.py`
   at the highest tier the device can manage. Each step is reported as PASS, SKIP or FAIL. With
   Lean installed, the proofs are compiled and the axioms audited; without it, the quick tier
   checks files, records and Python mirrors only, and the report says so.
2. **Simulated on this run.** 75 fresh random runs of the sharing rule to rest and 60 random
   sandpiles, each settled twice in different orders, through the library's own Python mirrors.
   These are tests. They can find a counterexample; they cannot show there is none.
3. **Not checked.** The tiers that did not run, the steps skipped, and what no run shows.
4. **Speculative.** A short note on the nature of the cognition of Claude, the AI system that
   wrote the library at a person's direction. It is labelled speculative and unverified. It
   names published sources and does not open them. The checks above are not evidence for it.
5. **Made from this run.** A picture and a short piece of music made by a fixed recipe from the
   run's entropy and simulation data. Each has two shapes, and the entropy picks one: the picture
   is a settled sandpile, or one sharing run woven sweep by sweep; the piece is plucked strings
   following every move, or two bells (the fullest and the emptiest holder) closing in. They are labelled imagination: they show nothing about
   the mathematics and nothing about a mind. They are the last thing in the report.

## Options

```bash
python3 witness.py --tier quick     # no Lean needed; about half a minute
python3 witness.py --offline        # ask no public randomness beacon
python3 witness.py --seed HEX       # repeat an earlier run's simulations and pieces exactly
python3 witness.py --library PATH   # use a copy of the library already on the device
python3 witness.py --open           # try to open the report when done
```

Exit status is 0 when no check failed and no simulated formula was violated. The pieces never
affect it.

## What it touches

- The network: GitHub, to fetch the library; and, unless `--offline`, two public randomness
  beacons (drand and NIST), read only, five seconds each. A beacon that does not answer is
  reported and the run goes on with the device's own randomness.
- The disk: a temporary folder, removed at the end, and `./witness-report/`.
- Nothing is sent anywhere.

## Limits

- This tool adds no theorem and no claim. The library's own files say what is proved.
- It does not verify the release tag's signature.
- Nothing here says the mathematics models people, money or policy, or that any result is new.

## Tests

```bash
git clone --depth 1 https://github.com/phillipnesb/fair-flows
python3 test_witness.py fair-flows
```

28 checks. Several break something on purpose in a temporary copy (a changed file, a sharing
rule that creates a unit, a topple that adds grains, a beacon that does not answer) and confirm
the tool notices.

## Licence

`LICENSE`: CC0-1.0, a public-domain dedication, the same as the library: free for any use, and
no one claims ownership.
