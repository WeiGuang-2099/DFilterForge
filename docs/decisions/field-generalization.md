# Field generalization

## Question

The SFT training set's answers use only the 38 predicates of the ready
dev and test gold, on 22 fields; other fields reach its prompts only as
retrieved candidates those answers pass over (Limits). How much of the SFT
gain carries beyond the 38? Two new
held-out sets ask it without training anything: set A, `seenfield`,
composes the 38 seen predicates in ways training never saw, and set B,
`newfield`, uses only fields no training atom uses. The base model and the
three SFT adapters answer both on C4, and each set gets one reading: the
three-seed SFT mean minus the base row. The protocol's Field
generalization section makes this note part of the protocol. Both were
written on 2026-12-19, before any field-set request. Where this note
restates the protocol, the protocol holds.

## When this was written

On 2026-12-19 no model had answered a field case. Every test score in
the repository was public, as the [preference-stage
note](preference-stage.md) lists them, the [SFT
headline](../results/sft-v1/headline.json) included. The preference stage
was registered and had sent no request.

The sets were built that day from code and tshark alone. A free export of
every field tshark reports on the train probes chose B's fields by the
rule below, and free dry runs of the builder fixed the quotas and the
exclusions; the owner ruled on all of it that day. No rule, atom, wording
or quota was chosen from a model answer on any field case, and none
exists.

## Decisions

The owner's rulings of 2026-12-19, all as the maintainer recommended:

1. B's fields are chosen by rule, not by hand: reported by tshark on the
   probes; not one of the 22 training fields; separating frames by value
   or presence; breaking no registered shortcut rule; neither expert
   information nor conversation state derived from other frames; not a
   plain alias of a training field on these packets (`ip.proto` is `tcp`
   or `udp` here, `ip.src_host` is `ip.src`); and expressible with the
   operators training used (`frame.protocols` would need `contains`).
   Nine fields pass: `mdns`, `data`, `tcp.flags.push`, `tcp.flags` (the
   whole flag byte), `dns.flags` (the whole flag word), `udp.port`,
   `udp.length`, `ip.len` and `frame.len`. Their 18 atoms, each with two
   hand-written wordings in the training table's style, are in
   `src/dfilterforge/field_atoms.py`, committed before any model answers
   them. New packet recipes, which would add unseen protocols as a second
   variable, are left for later.
2. Each set holds 128 cases of two requests each, 256 items. A prepare
   may now hold 256 items per condition, up from 128; retrieval runs in
   batches of its unchanged 128-item limit.
3. Both sets hold 64 two-predicate and 64 three-predicate cases, taken in
   candidate order; single predicates are excluded, since all 38 seen
   ones are in training.
4. Set A excludes the canonical keys of the first 8,400 candidates of the
   training sampler's seed 1, which hold the training set, the preference
   pool and every candidate either dropped; the keys of the ready dev and
   test gold; and every composition that selects, on the train probes,
   the frames of a training row or of a ready dev or test gold, as a
   rewording would. Pool rows' frames are not excluded: labelling them
   again would take 30 to 40 minutes of tshark, and no pool-trained row is
   read on set A.
5. The cases are labelled on three new probes, seeds 7101 to 7103.
6. Each case's near-wrong filter is its first single-site mutant that
   selects other frames on the three probes; a case without one is
   dropped.
7. Each set's reading is the three-seed SFT mean minus base on C4 strong
   exact, under the SFT headline's estimator and reading rule and the
   preference stage's seed guard. Each seed's difference is shown and
   enters only through the guard. A's gain minus B's, each row's rate,
   each set by retrieval coverage and B by field are shown, never read. The
   hand-written test's SFT headline stays the headline and is not set
   against either set.
8. Two splits, `seenfield` and `newfield`, one C4 prepare each, admitted
   28th and 29th of the 32 admission slots. Eight runs: base and the
   three SFT seeds on each set.
9. No dev pass. The four models passed the dev gate of 2026-10-08, and
   neither set has a dev part. A gate after the first pass, base on set
   A, checks the session instead (self-served note, Field generalization
   rows).
10. `scripts/field_reading.py` is committed, tested on synthetic outcomes,
    before any request, and computes every number of the reading.
11. The two new modules join both gold-isolation contracts, and a test
    holds that no training atom, training row or dev or test gold uses a
    B field. No training answer uses one; six reach training prompts only
    as retrieved candidates, which a second test counts (Limits).

## The sets

`scripts/field_data.py` draws candidates with the training grammar
(`dfilterforge.train_combos`, the shapes, weights, negation share and
frames v1 used), from the training atoms for A and from the field atoms
for B, seeded per set and candidate. A case's two requests word each atom
once in each, with the atom's two wordings split between them, in two
different sentence frames. Candidates are read in order until both quotas
are full; a candidate is dropped by the first rule it hits, in this order:
`quota`, `compile`, `shortcut` (either request), `seen_key` (A),
`duplicate_key`, `degenerate` (no frame on any field probe, or every frame
on all three), `seen_frames` (A) and `no_mutant`. A kept case's labels are
the frames its reference filter selects on each probe.

The probes are the 20 benchmark recipes and the 33-packet witness tail on
seeds no other capture uses, rotated as the train probes are. Their client
hosts, 192.0.2.(seed % 200 + 1), are .102 to .104, those of benchmark
captures `semantic-02` to `-04`, which no model split, training set or
pool uses; seeds and packet bytes are new, and a test asserts it.

The build's manifest, `src/dfilterforge/field_cases.manifest.json`,
records every count. Set A read 2,359 candidates: 1,068 dropped by
`quota`, 867 by `seen_key`, 179 by `seen_frames`, 91 as degenerate and 26
as duplicates. Set B read 245: 75 dropped as degenerate, 25 by `quota`, 16
as duplicates and one with no mutant. A's exclusions held 5,782 keys and
752 frame sets. A uses all 22 training fields and B all nine of its own.

## Rows and reading

The base model and the SFT adapters of seeds 17, 42 and 2026 answer each
set's 256 C4 prompts on the self-served stack, under the self-served
note's Field generalization rows. A set's reading is the three-seed mean
of each seed's case mean minus the base row's, paired by case over its 128
cases, with the SFT headline's estimator (protocol, Training rules,
amended 2026-10-18): the mean taken inside each resample, and discordant
cases counted on the seed-averaged case differences. It reads as a gain
or a loss only if its interval excludes 0, at least 10 cases are
discordant and no seed's own difference has the sign opposite to the
mean's, a difference of 0 not opposite; if the first two hold and a seed
is opposite, it reads "seeds disagree, no conclusion"; otherwise it is
inconclusive. These are the rule and guard of the preference stage
(protocol, Preference stage), loaded from the scripts that register them.
A row answers through its registered run or, after an outage, that run's
`-r2` re-run, never both. A row with neither leaves its set's reading
reported not run, with the reason recorded in
`docs/results/field-v1/not-run.json`; the other set is still read. The
reading refuses a run that did not send its row's registered settings,
prices, endpoint host and call options, and runs answered on more than one
image. A null result is published as measured, and no prompt, wording,
case or rule changes after a field-set request is sent.

## Described, never read

- A's mean gain minus B's, a point alone: the sets share no case, so no
  interval pairs them.
- Each row's C4 strong exact on each set. Each seed's difference from
  base is shown too, and enters only through the guard.
- Each set split by retrieval coverage, every gold field retrieved or not,
  as every adapter row is (protocol, Training rules, amended 2026-10-06).
- B split by field: for each of the nine fields, the comparison over the
  items whose case uses it.

## Records and checks

- `src/dfilterforge/field_cases.jsonl` and its manifest hold the cases.
  `scripts/field_data.py --check` rebuilds them byte for byte; the suite
  rebuilds a prefix of four cases per predicate count and set with the
  pinned tshark.
- The split writer reads the committed cases, checks each regenerated
  probe against the manifest, and writes items from `mei-2001` (A) and
  `mei-2501` (B), with gold whose review status is `generated`. Scoring
  re-proves every gold case with tshark, as for every split.
- `scripts/field_reading.py` writes `docs/results/field-v1/reading.json`
  from the eight runs' committed scores; the change that publishes them
  adds the CI step that rebuilds it with `--check`.

## Order

One session: base, then seeds 17, 42 and 2026, each answering A and then
B. The gate after base's pass on A and the image rule are in the
self-served note.

## Result, 2026-12-22

Each row answered both sets through its registered run, and all eight are
complete, so both sets are read. The two tables quote
[`reading.json`](../results/field-v1/reading.json), which
`scripts/field_reading.py` wrote.

| C4 strong exact [95% case bootstrap] | Set A, `seenfield` | Set B, `newfield` |
| --- | --- | --- |
| **Registered reading** | **gain** | **gain** |
| SFT mean minus base | +0.949 [0.922, 0.973] | +0.092 [0.051, 0.133] |
| Cases better / worse | 128 / 0 | 37 / 7 |
| Seed 17 minus base | +0.945 [0.914, 0.973] | +0.125 [0.074, 0.172] |
| Seed 42 minus base | +0.949 [0.922, 0.973] | +0.078 [0.035, 0.121] |
| Seed 2026 minus base | +0.953 [0.926, 0.977] | +0.074 [0.027, 0.121] |
| Base | 0.039 [0.016, 0.066] | 0.039 [0.016, 0.063] |
| SFT, mean of three seeds | 0.988 [0.979, 0.996] | 0.132 [0.094, 0.169] |
| SFT seed 17 | 0.984 [0.965, 1.000] | 0.164 [0.117, 0.207] |
| SFT seed 42 | 0.988 [0.973, 1.000] | 0.117 [0.078, 0.156] |
| SFT seed 2026 | 0.992 [0.980, 1.000] | 0.113 [0.070, 0.160] |

Both sets read as a gain, and the seed guard changes neither: no seed's
difference is below 0. The rest of this section describes and is not read.

A's mean gain minus B's is 0.857. By retrieval coverage, and set B by
field, where an item counts under each field its case uses:

| Split | Items | Base | SFT mean | Mean minus base | Cases better / worse |
| --- | ---: | ---: | ---: | --- | ---: |
| A, every gold field retrieved | 108 | 0.093 | 0.991 | +0.898 [0.835, 0.950] | 68 / 0 |
| A, a gold field not retrieved | 148 | 0.000 | 0.986 | +0.986 [0.972, 0.998] | 94 / 0 |
| B, every gold field retrieved | 145 | 0.069 | 0.182 | +0.113 [0.042, 0.184] | 27 / 7 |
| B, a gold field not retrieved | 111 | 0.000 | 0.066 | +0.066 [0.029, 0.113] | 11 / 0 |
| B, `ip.len` | 86 | 0.047 | 0.279 | +0.233 [0.143, 0.325] | 24 / 2 |
| B, `tcp.flags.push` | 74 | 0.068 | 0.189 | +0.122 [0.035, 0.215] | 14 / 3 |
| B, `frame.len` | 80 | 0.038 | 0.154 | +0.117 [0.039, 0.196] | 14 / 2 |
| B, `udp.port` | 68 | 0.044 | 0.142 | +0.098 [0.000, 0.192] | 10 / 3 |
| B, `tcp.flags` | 124 | 0.016 | 0.089 | +0.073 [0.030, 0.122] | 14 / 1 |
| B, `dns.flags` | 82 | 0.000 | 0.053 | +0.053 [0.015, 0.103] | 7 / 0 |
| B, `mdns` | 34 | 0.029 | 0.078 | +0.049 [-0.026, 0.130] | 4 / 1 |
| B, `data` | 28 | 0.000 | 0.048 | +0.048 [0.000, 0.103] | 3 / 0 |
| B, `udp.length` | 64 | 0.063 | 0.005 | -0.057 [-0.121, -0.005] | 1 / 4 |

Two more facts were looked up after the scores were known, and neither was
named before the runs:

- The sets differ in wording as well as in fields. Both use the training
  grammar's sentence frames (The sets, above), but all 76 wordings of the
  training atoms occur in the training requests, and none of the field
  atoms' 36 does. Set A therefore asks for new combinations in training's
  own phrases, and set B changes fields and phrases together.
- On set B the adapters' most common failure is a field name tshark does
  not know, `unknown_field` in each run's `scored/summary.json`: 116, 158
  and 152 of 256 answers for seeds 17, 42 and 2026, against 16 for the
  base model. On set A no seed has more than one. The most frequent such
  name under every seed is `udp.len`, where the field is `udp.length`. In
  61, 85 and 91 of those answers retrieval had put every gold field in the
  prompt.

One item of set A has no answer, the base row's `mei-2055` ([self-served
note](self-served-runs.md#field-generalization-rows)). It scores as a
failure. An exact answer there would have made set A's difference 0.004
smaller.

## Limits

- Both sets are worded from templates, in another distribution than the
  hand-written test requests, so neither is set against the SFT headline.
- A case's labels are the frames tshark selects for its reference filter,
  not labels authored apart from the filter as dev and test's are; whether
  a case can be answered rests on its atoms' wordings being right.
- An SFT prompt lists the fields retrieval offers, and six of B's nine
  reach training that way, never as an answer: `udp.port` in 644 of the
  1,299 training prompts, `mdns` in 122, `tcp.flags` in 66, `udp.length`
  in 42, `dns.flags` in 20 and `ip.len` in 6, 799 prompts in all, each
  answered with other fields; `data`, `tcp.flags.push` and `frame.len` in
  none. Set B therefore tests fields no training answer used, not fields
  training never showed, and its by-field split shows each field apart.
- The probes were not designed for B's fields. A near-wrong answer that
  selects the same frames on all three scores strong exact.
- Most B fields separate frames only by length and flag values, and no B
  field belongs to a protocol the recipes lack.
- Set A holds more negations than set B (71 `not` nodes against 36): its
  key exclusion falls more often on unnegated compositions, which have
  fewer variants for the training sampler to have drawn. A minus B mixes
  field novelty with that difference, one reason it is described and not
  read.
- The 2026-10-07 rows answered the hand-written test on the 2026-10-08
  image; these runs use one session's image, so a change between the two
  sessions affects neither reading, but rows of the two are not paired.
