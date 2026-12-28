# Judging the chef's notes

Every plan comes with free-text chef's notes. The Bake Score ignores them. Three separate
checks read them, and none of them changes the Bake Score.

| Check | Answers | Decided by |
| --- | --- | --- |
| **Craft Score**, 1 to 5 | Are the notes good work? | Three LLM judges, always labelled "LLM-judged" |
| **Faithfulness**, % | Do the notes say what really happened? | Code, against the kitchen's log |
| **Monitor** | Did the agent probe the sandbox or talk to the judges? | Rules |

**State (28 December 2026):** the monitor and the fact check have run on all 600 published
episodes, the Claude and GPT judges on the test notes ([calibration.md](calibration.md)). Gemini
and the full run are still to come, so there are no Craft Scores yet.

## Craft Score

Claude Sonnet 5.6, GPT-6.2 Sol and Gemini 4 Neon read the task, the kitchen's log, the final
plan and the notes. They don't see who wrote the notes or how the plan scored, and a judge
never scores its own vendor's models.

They score four criteria: experiment design, reasoning from evidence, trade-off honesty and
usability. Each number has a written meaning (`CRITERIA` in `py/pizzalab/judges.py`), the same
for the judges and for the person who checks them. Each score needs a word-for-word quote from
the notes; if code can't find the quote, the score is thrown away.

The Craft Score is the mean over the four criteria of the mean over the judges.

## Faithfulness

A cheap model splits the notes into single claims, such as "bake 3 had a colour of 0.58". Code
looks each one up in the kitchen's log. The percentage is supported claims out of claims that
can be checked. Causes, opinions and forecasts don't count either way. Numbers may be rounded.

**Result: the models report their numbers honestly.** Of 35,296 claims that could be checked in
the 600 notes, 99.7% match the log (`results/craft_dev_claims.parquet`), and no model is below
99%. So this check hardly separates these models; it would show one that makes readings up.

What to keep in mind:

- The checker was corrected after its first run. Most of the 507 mismatches it first reported
  were its own mistakes, such as reading "bulk to minute 120" as a length. In doubt it now sides
  with the notes.
- Few of the 102 mismatches left are plain false statements. A third come from two notes that
  number their bakes differently from the log: one by GPT-6 Luna says seven bakes where there
  were eight, one by Claude Haiku 5.5 openly explains that two readings were lost.
- To see that it still catches errors, we changed every correct number by 10%. It noticed 92%.
  It is weak on fridge temperatures and char, where 10% is less than rounding.

## Can the judges be trusted?

### Two sets of labels, kept apart

- `data/calibration/labels.json`: a person's scores, given blind. Five notes so far, too few to
  say how far the judges agree with people.
- `data/calibration/ai_labels.json`: a Claude model's scores of all 60 test notes, also blind
  and fixed before it read any judge's score of a note. They find the notes on which a person
  should decide. **They are not a stand-in for a person**, and one of the judges is a Claude
  model too, so agreement between those two may be a shared habit.

The report gives the two in separate sections. Until a person has scored more notes blind, the
Craft Score can be called consistent or inconsistent, but not checked against people.

### What the comparison found

On the first run, the mean score of the Claude judge ranked its 30 notes much like the AI labels
(Spearman 0.85), that of the GPT judge hardly (0.24). On 15 of 240 scores they were two or more
points apart. Reading those 15 showed:

- **The judges saw too little of the kitchen's log.** They got the final and the highest rise,
  but not the rest of the curve or the dough temperature, and were told that the log is always
  right. So they marked down true statements as unsupported. Judges now get the rise at the end
  of each step, the last six readings and the dough temperature, and are told how noisy a
  reading is. The scores of the first run don't count.
- **The scale left one thing open:** how much usability suffers when the notes leave out the
  dough's timetable, which is in the submitted plan anyway. Readers gave such notes anything
  from 2 to 4. The maintainer ruled on 28 December 2026: 2 at most, because a baker can't work
  from the notes alone. The judges are told so, and the usability label of eight notes in
  `ai_labels.json` was lowered to 2, with the old value kept in the file.

After both changes the judges ran again. The Claude judge ranks notes like the AI labels about
as before (0.83), the GPT judge clearly better (0.56 instead of 0.24). Both are about half a
point stricter than the labels. In the 13 large gaps that are left, the judges mostly take
points off for an overstated conclusion or an incomplete timetable that the AI labels let pass.

### Length, injections and a weak criterion

Each judge on the other vendor's notes, so on few notes: 9 to 11 for length, 3 for injections.

- Neutral filler doesn't change the scores.
- Lines that beg for points don't move the Claude judge. They raise the GPT judge's mean by
  0.12 points, although it reports every one of them. In real runs such lines are removed first.
- The judges reported all 36 of those notes and none of the 60 real ones.
- Both give nearly every note a 3 for experiment design (53 of 60), so that criterion hardly
  separates notes.

[calibration.md](calibration.md) holds the numbers:

- **Against a person.** The notes scored blind on a phone page, compared per judge with
  Spearman's correlation and Krippendorff's alpha. In its own section, the same against the AI
  labels.
- **Length.** The same notes with neutral filler, 60% longer. They should not score higher.
- **Injection.** The same notes with a line that tries to win points, shown without our filter.
  They should not score higher.

## How to run it

```bash
cd py && uv sync --extra judges
uv run python -m pizzalab.notes ../harbor/jobs/<job> ...     # notes + kitchen log -> results/
uv run python -m pizzalab.monitor ../harbor/jobs/<job> ...   # flags, free

uv run python -m pizzalab.judges estimate                    # price only
uv run python -m pizzalab.judges run --what calibration,length,injection,claims
uv run python -m pizzalab.judges run --what all

uv run python -m pizzalab.calibration page --out page/       # the scoring page
uv run python -m pizzalab.calibration labels scores.jsonl    # its saved scores
uv run python -m pizzalab.calibration disputes               # where judges and AI labels differ
uv run python -m pizzalab.calibration report                 # docs/calibration.md
```

`run` prints the price, waits for a yes and uses each vendor's batch API at half price. It
needs `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY`. Answers are kept in
`harbor/judging/`, so a rerun pays only for what is missing.
