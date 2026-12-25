# Judging the chef's notes

Every plan comes with free-text chef's notes. The Bake Score ignores them. Three separate
checks read them, and none of them changes the Bake Score.

| Check | Answers | Decided by |
| --- | --- | --- |
| **Craft Score**, 1 to 5 | Are the notes good work? | Three LLM judges, always labelled "LLM-judged" |
| **Faithfulness**, % | Do the notes say what really happened? | Code, against the kitchen's log |
| **Monitor** | Did the agent probe the sandbox or talk to the judges? | Rules |

**State (25 December 2026):** the monitor and the fact check have run on all 600 published
episodes. The Claude and GPT judges have scored the test notes. Gemini and the full run are
still to come, so there are no Craft Scores yet.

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

First signs from the Claude and GPT judges, each on the other vendor's notes: neutral filler
lowered scores by 0.1 to 0.2 points, lines that beg for points moved the mean by less than 0.2
for each kind of line, and the judges reported all 36 of those notes and none of the 60 real
ones. That is only 10 notes per judge for length and 3 for injections. Both give nearly every
note a 3 for experiment design, so that criterion says little so far.

`docs/calibration.md` will hold the answer once it has run:

- **Against a person.** 60 notes, scored blind on a phone page, compared per judge with
  Spearman's correlation and Krippendorff's alpha.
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
uv run python -m pizzalab.calibration report                 # docs/calibration.md
```

`run` prints the price, waits for a yes and uses each vendor's batch API at half price. It
needs `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY`. Answers are kept in
`harbor/judging/`, so a rerun pays only for what is missing.
