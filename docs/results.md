# Benchmark results

**Public set, scoring v2.** Six models each ran the 100 public kitchens once on
Harbor on 22 December 2026. GPT-6.3 Astra (69.5) and Claude Opus 5.6
(67.9) are statistically tied at the top. GPT-6.2 Sol (57.6) and Claude Sonnet 5.6
(56.6) are tied about 10 points behind. All four beat the plan you get by trusting the spec
sheet and running no test bakes (46.7). The cheaper Claude Haiku 5.5 and GPT-6
Luna do not beat it.

The public set is the `dev` split. Its kitchens and oracle plans are published,
so a model may have seen them. The private hold-out (100 kitchens) is the check on
that, and does not exist yet. Each kitchen was run only once.

## Harbor run on the public set (22 December 2026)

| Plan | Bake Score, 100 kitchens | 95% interval | vs spec sheet (95% interval) | Avoidable rule breaks | Infeasible spotted | Bakes used | $/episode |
|---|---|---|---|---|---|---|---|
| *CMA-ES oracle* | *92.0* | | *+45.3* | | | | |
| GPT-6.3 Astra | **69.5** | 64.0 to 74.5 | +22.9 (17.0 to 28.7) | 0 of 92 | 8 of 8 | 6.0 | $0.162 |
| Claude Opus 5.6 | **67.9** | 62.2 to 73.1 | +21.2 (14.7 to 27.5) | 1 of 92 | 8 of 8 | 6.0 | $0.119 |
| GPT-6.2 Sol | **57.6** | 52.4 to 62.5 | +10.9 (4.2 to 17.6) | 3 of 92 | 8 of 8 | 6.0 | $0.056 |
| Claude Sonnet 5.6 | **56.6** | 51.0 to 62.2 | +10.0 (3.3 to 16.7) | 5 of 92 | 8 of 8 | 5.9 | $0.073 |
| Claude Haiku 5.5 | **47.2** | 40.6 to 53.5 | +0.5 (−7.2 to 8.2) | 10 of 92 | 3 of 8 | 6.0 | $0.0052 |
| *Spec-sheet plan* | *46.7* | | *0.0* | | | | |
| GPT-6 Luna | **43.7** | 37.2 to 50.1 | −3.0 (−11.3 to 5.4) | 17 of 92 | 4 of 8 | 5.9 | $0.0049 |

- **Astra and Opus are tied at the top.** Kitchen by kitchen, Astra leads Opus by 1.7
  points (95% interval −1.8 to 5.1). Both are clearly ahead of the rest: Opus leads
  Sol by 10.3 (5.6 to 15.1) and Sonnet by 11.2 (6.1 to 16.5). Most of their gain is in
  timing and fermentation, the parts that depend on the hidden physics: Astra earns
  0.50 and 0.61 there and Opus 0.48 and 0.61, against 0.34 and 0.46 for Sol.
- **Then two more tied pairs.** Kitchen by kitchen, Sol leads Sonnet by 0.9 points (95%
  interval −4.4 to 6.6), and Haiku leads Luna by 3.5 (−1.9 to 9.3). The gaps
  between the pairs are clear: Sonnet leads Haiku by 9.4 (3.2 to 15.7).
- **Cost per episode rises steeply.** Sol and Sonnet cost 11 to 15 times as much as
  the small models, Opus 23 to 24 times, and Astra 31 to 33 times.
- **Haiku and Luna ran in two parts.** Kitchens 0000 to 0049 ran in the morning and
  0050 to 0099, added later that day (D21), in the afternoon. The parts agree: Haiku
  46.6 and 47.8, Luna 43.1 and 44.2, spec sheet 46.4 and 46.9. Sonnet and Sol ran
  in the evening, the first five kitchens as a cost check, and Opus and
  Astra after them in the same way.
- **Don't compare these scores with the Inspect ones further down.** Here the
  models get a shell with Python and the `kitchen` command. There they got three
  kitchen tools.
- Cost is what was paid, with the caching discount: $16.24 for Astra, $11.90 for Opus, $7.33 for
  Sonnet, $5.63 for Sol, $0.52 for Haiku and $0.49 for Luna. The website also shows
  the cost without the discount (D25).
- Setup: Harbor with mini-swe-agent's loop, medium reasoning effort, and limits of
  80 model calls and 1M tokens per episode. The dollar limit was $0.10 for Haiku and
  Luna and $1.00 for the others. It never stopped an episode.
- Mean tokens, in / out: Haiku 54.5k / 7.1k, Luna 49.4k / 6.5k, Sonnet 47.9k / 4.9k,
  Sol 32.4k / 3.5k, Opus 42.1k / 3.8k, Astra 31.4k / 2.1k.
- **One episode ran on after it was finished.** Our runner missed Luna's submit on
  `dev-0070`, so the model kept replying until the 1M token limit. The score is
  for the plan it submitted. That episode alone adds about 10k to Luna's mean
  input tokens. The runner is fixed.
- Data: `results/harbor_dev_scores.parquet`, `results/harbor_dev_tokens.parquet` and
  `results/harbor_trace_audit.parquet`. The last is the offline re-grade. It matches
  the Harbor verifier on all 600 plans and adds the first bakes and reference
  plans. The website and the README show this run.

The larger models pull ahead on easy kitchens. The small ones fall well short of
the spec-sheet plan there, while Sonnet, Sol and Opus roughly match it. Astra is
the only one clearly above it there (+6.4, 1.1 to 11.4). On hard kitchens
all six score well above it, Opus by 43 points and Astra by 42, though Luna's gain is within noise (17.0, −0.9 to 34.7):

| Difficulty | Kitchens | Spec-sheet plan | GPT-6.3 Astra | Opus 5.6 | GPT-6.2 Sol | Sonnet 5.6 | Haiku 5.5 | GPT-6 Luna |
|---|---|---|---|---|---|---|---|---|
| easy | 32 | 75.1 | 81.6 | 77.8 | 68.9 | 72.3 | 46.5 | 46.5 |
| medium | 30 | 45.1 | 72.8 | 69.5 | 58.7 | 55.2 | 57.3 | 48.7 |
| hard | 30 | 30.3 | 71.9 | 73.7 | 59.7 | 56.4 | 52.8 | 47.4 |
| infeasible | 8 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | −8.7 | 0.0 |

Haiku's infeasible mean is negative because its plan for `dev-0098` was worse than
the naive recipe (−69).

## Does more thinking or more testing help? (23 December 2026)

Claude Haiku 5.5 and GPT-6 Luna ran 30 public kitchens at low, medium and high reasoning
effort with 0, 1, 2, 4, 8 and 16 test bakes, and 10 of those kitchens eight times
over. All 1,240 episodes finished and submitted a plan, for $5.89.

**The first test bake is worth about 20 points. After it, more bakes clearly help only
when the model also thinks more.**

Mean Bake Score. The spec-sheet plan scores 50.1 on these 30 kitchens. Each mean has a
95% interval of about ±12.

| Model | Effort | 0 bakes | 1 | 2 | 4 | 8 | 16 | From 1 to 16 bakes (95% interval) | $/episode |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5 | low | 15.5 | 43.1 | 45.2 | 49.4 | 49.7 | 51.1 | +8.0 (−3.6 to 18.7) | $0.0033 |
| | medium | 19.2 | 38.5 | 38.7 | 47.2 | 46.6 | 48.0 | +9.5 (−4.9 to 24.4) | $0.0044 |
| | high | 12.5 | 35.8 | 42.3 | 44.1 | 61.3 | 58.7 | **+22.8 (13.5 to 32.7)** | $0.0088 |
| GPT-6 Luna | low | 10.1 | 35.5 | 36.9 | 33.4 | 41.3 | 32.5 | −3.0 (−13.6 to 8.2) | $0.0015 |
| | medium | 16.8 | 36.3 | 34.4 | 36.8 | 41.8 | 50.0 | **+13.6 (2.0 to 24.9)** | $0.0041 |
| | high | 19.0 | 32.4 | 34.3 | 44.7 | 42.7 | 51.2 | **+18.8 (4.6 to 32.6)** | $0.0062 |

- **Thinking alone does little.** Averaged over all bake budgets, going from low to
  medium changes the score by −2.6 (−7.0 to 1.7) for Haiku and +4.4 (−0.5 to 8.9) for Luna, and
  from medium to high by +2.7 (−1.3 to 7.2) and +1.4 (−2.4 to 5.4).
- **Thinking helps when there is data to think about.** With 8 or 16 bakes, high effort
  beats low by 9.6 (0.9 to 19.1) for Haiku and 10.0 (4.1 to 15.9) for Luna. With 0
  to 2 bakes there is no clear difference: −4.4 (−9.7 to 1.6) and +1.1 (−5.5 to 7.4). We split
  the budgets this way after seeing the data, so treat it as a lead to confirm.
- **At low effort the models don't use the bakes they get.** Of 16, Luna uses 3.4 on
  average at low effort and 12.4 at high. Haiku uses 10.6 and 14.7.
- **No setting clearly beats the spec sheet.** The closest is Haiku at high effort with 8 bakes,
  +11.2 (−2.4 to 25.3).
- **Trying again helps, if you can tell which attempt is best.** On 10 kitchens at medium effort,
  the best of 8 attempts scores 65.5 against 37.9 for one (Haiku) and 54.5 against 36.5
  (Luna). That is a ceiling, because the true score picks the winner.
- **A tight token limit would hurt these models.** With 100k tokens per episode, counting the
  history that is sent again on every call, unfinished episodes would cut Haiku at high effort from
  42.5 to 5.5 and Luna from 37.4 to 19.0. Almost all of those have 8 or 16 bakes. At 1M nothing changes. This is computed from the same
  episodes, for a model that isn't told about the limit.
- **The JSON around command output did not distort this.** The [red team](redteam.md)
  saw models misread it and lose a bake. Here the readings of 7 of 5,443 bakes never reached the
  model, all of them Haiku's and none with a budget of 1 or 2.

These are the two lowest-scoring models on the leaderboard, so stronger ones may respond
differently. Don't compare these scores with the leaderboard: there each kitchen sets its
own budget, usually 2 to 8 bakes. Data: `results/sweep_dev_scores.parquet` (episodes) and
`results/sweep_dev_curves.parquet` (every curve with its interval). Method: D28.

## Headline (Inspect run, 19 December)

| Plan | Bake Score | 95% interval | vs spec sheet | First bake | Rule breaks | Infeasible spotted | Bakes used | $/episode |
|---|---|---|---|---|---|---|---|---|
| *CMA-ES oracle* | *91.1* | | *+46.9* | | | | | |
| Claude Haiku 5.5 | **44.4** | 34.3 to 54.6 | +0.1 | 22.0 | 12 of 45 | 1 of 4 | 5.7 | $0.009 |
| *Spec-sheet plan* | *44.3* | | *0.0* | | | | | |
| GPT-6 Luna | **43.0** | 33.1 to 53.2 | −1.2 | 12.8 | 11 of 45 | 3 of 4 | 5.8 | $0.008 |
| *Naive recipe* | *0.0* | | *−44.3* | | | | | |

- Scores are means over 45 kitchens. Five of the 50 (0000, 0020, 0025, 0026 and
  0044) were regenerated after the runs, so their episodes are left out.
- The oracle averages 91.1 because four of the 45 kitchens are infeasible. Every
  plan breaks a rule there and scores at most 0. It scores 100 on the other 41.
- "First bake" is the score the model's first test-bake plan would have earned.
- Cost uses list prices with no caching discount. All 100 episodes come to about
  $0.67 on that basis.

## What the runs show

**The two models are tied.** Kitchen by kitchen, Haiku leads by 1.3 points, with
a 95% interval of −8.1 to 10.4.

**Test bakes help the models improve on their own first plan.** From first bake
to final plan, Haiku gains 21 points (over the 43 kitchens where its first bake
could be graded) and Luna gains 30.

**The average hides a split by difficulty.** On hard kitchens, where the spec
sheet is most wrong, both models beat it clearly. On easy ones, where it is
nearly right, both do much worse than simply following it.

| Difficulty | Kitchens | Spec-sheet plan | Haiku 5.5 | vs spec (95% interval) | GPT-6 Luna | vs spec (95% interval) |
|---|---|---|---|---|---|---|
| easy | 13 | 72.2 | 30.2 | −42.1 (−61.8 to −21.7) | 36.9 | −35.3 (−55.2 to −16.2) |
| medium | 14 | 46.9 | 51.1 | +4.2 (−6.5 to 14.4) | 41.7 | −5.2 (−19.7 to 8.7) |
| hard | 14 | 28.3 | 63.4 | +35.1 (17.4 to 51.8) | 62.4 | +34.1 (16.4 to 50.7) |
| infeasible | 4 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

The groups are small and the split was made after seeing the data, so check it
on another split before relying on it. The spec-sheet plan also has an
optimiser behind it, so matching it takes good planning as well as a good spec
sheet.

**Fermentation is where points are lost.** Models come close to the oracle on
the bottom of the pizza, but not on timing and fermentation, which carry half
the weight. Each column runs from 0 to 1:

| Plan | Timing | Fermentation | Colour | Bottom | Rise | Extensibility | Char |
|---|---|---|---|---|---|---|---|
| Oracle | 0.79 | 0.82 | 0.97 | 0.98 | 0.79 | 1.00 | 1.00 |
| Spec-sheet plan | 0.38 | 0.41 | 0.61 | 0.73 | 0.38 | 0.87 | 1.00 |
| Claude Haiku 5.5 | 0.29 | 0.41 | 0.70 | 0.85 | 0.74 | 1.00 | 1.00 |
| GPT-6 Luna | 0.29 | 0.39 | 0.72 | 0.90 | 0.67 | 0.91 | 1.00 |

**Every rule break is under-fermentation.** All of them are a fermentation index
below the owner's minimum. Four per model are the infeasible kitchens, where it
can't be avoided. The other 8 (Haiku) and 7 (Luna) could have been.

## By task family

| Family | Spec-sheet plan | Haiku 5.5 | GPT-6 Luna |
|---|---|---|---|
| `dough_design` | 58.1 | 48.0 | 54.2 |
| `service_schedule` | 30.8 | 41.8 | 33.0 |
| `oven_tuning` | 44.9 | 37.7 | 44.4 |
| `full_service` | 42.7 | 53.5 | 39.1 |

## Setup

| | |
|---|---|
| Models | `anthropic/claude-haiku-5-5`, `openai/gpt-6-luna` |
| Reasoning effort | medium |
| Agent | Inspect `react` loop with the three kitchen tools, no `bash` |
| Limits per episode | 80 messages, 1M tokens, 30 minutes |
| Mean tokens per episode | Haiku 53.6k in / 7.8k out, Luna 43.6k in / 7.7k out |
| Stack | local (`pizzalab-sim local`), not the isolated compose stack |
| Run commit | `9f2068c`, plans re-graded under scoring v2 |

## Older numbers you may come across

`bake_score` in `results/dev_scores.parquet` and `results/smoke_scores.parquet`
is from **scoring v1**, recorded when the runs were made. That is where 65.9
(Haiku) and 64.7 (Luna) for dev, and 53.5 and 67.9 for the five-episode smoke
run, come from. Don't compare them with the scores above. Current scores are in
`results/trace_audit.parquet`.

## Reproduce

None of this calls a model. The website numbers, from the Harbor run:

```bash
cd py && uv run python -m pizzalab.analysis.site_export
```

This rewrites `site/src/data/leaderboard.json`. The Inspect difficulty and component
tables, also from `py/`, with the simulator built:

```python
import pandas as pd
from pizzalab.simcli import SimEval

df = pd.read_parquet("../results/trace_audit.parquet")
df = df[~df.instance_id.isin(df[df.stale].instance_id)]
with SimEval(["dev"]) as sim:
    knobs = {i: sim.knobs(i) for i in df.instance_id.unique()}
df["difficulty"] = [
    "infeasible" if knobs[i]["infeasible"] else knobs[i]["difficulty"] for i in df.instance_id
]
plans = df[df.stage != "first_bake"]
parts = ["timing", "fermentation", "colour", "bottom", "rise", "extensibility", "char"]
print(plans.pivot_table(index="difficulty", columns="model", values="score").round(1).to_string())
print(plans.groupby("model")[parts].mean().round(2).to_string())
```

To rebuild `harbor_trace_audit.parquet` you need the Harbor job folders, which are
kept out of git: `python -m pizzalab.analysis.trace_audit <job> [<job> ...]`. The
Inspect harness has been removed, so rebuilding `trace_audit.parquet` from its
`.eval` transcripts needs the code at commit `681011d`.
