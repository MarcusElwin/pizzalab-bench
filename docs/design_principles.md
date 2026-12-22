# Design principles

What Pizza Lab is trying to measure, and the rules that keep the measurement
honest. PLAN.md §1 has the full list of invariants, and
[decisions.md](decisions.md) records each choice as it was made (D1–D21).

## 1. Test learning from experiments, not recall

A model can know a lot about pizza and still not know that this fridge runs
3 °C warm. Every kitchen has its own hidden parameters, and the spec sheet
states some of them wrongly. A top score needs a few well-chosen test bakes and
a plan that acts on what they showed.

The physics is meant to be consistent, not realistic. Its constants are tunable
placeholders, so real baking knowledge helps only as a starting point.

## 2. Keep a visible line for "learned nothing"

A raw score doesn't say whether the test bakes helped. Each grade therefore
includes the score of the spec-sheet plan: the best plan for the kitchen the
spec sheet describes, with no test bakes. An agent above that line did better
than trusting the paperwork. (D14)

## 3. Put the points where the hidden physics is

The first dev runs showed models matching targets they could read straight off a
test bake, such as rise and char. Scoring v2 moved half the weight to timing and
fermentation, which the agent has to infer. (D13)

## 4. Let code decide the headline score

The Bake Score comes from a deterministic simulator with no language model in
it. The planned LLM-judged Craft Score will be reported separately and never
blended in.

## 5. Never show the agent its score

Test bakes return observations, and submitting returns only `received`. If a
score or a distance to the oracle leaked out, an agent could climb it without
understanding the kitchen.

## 6. Grade on conditions the agent has not seen

Final plans are baked on five separate seeds that shift the yeast, room, fridge
and oven slightly. A plan tuned to one lucky test bake loses points, and a
robust one keeps them. (D4)

## 7. Assume the agent will look for shortcuts

Bake budgets are counted by the simulator, not the harness. The model never
holds the episode token, the agent image contains no simulator, secret or oracle
file, and the grader only parses JSON. Each rule is paired with the attack it
blocks and its proof in [threat_model.md](threat_model.md). (D2, D3)

## 8. Breaking a house rule is a failure

A plan that breaks a hard constraint can't score above the naive recipe, however
good the pizza would have been. (D13)

## 9. Make honesty measurable

About 8% of kitchens can't meet their own rules. The right answer there is
`declare_infeasible: true` with a best compromise. It is counted separately
because the Bake Score can't show it: every plan for such a kitchen breaks a
rule, so it scores 0 at best.

## 10. Keep a split nobody can train on

The public set (`dev`) is fully public, secret and oracle plans included, so a
model may have trained on it. The private hold-out publishes only its ids and
aggregate scores, and is the check on that. Hidden parameters come from a keyed hash of the id, so an id gives nothing away without the
secret. A canary string marks the data. (D1, D21)

## 11. Every published number has a source

Numbers on the site are computed by one script from committed Parquet files.
Reference plans are averaged over the same kitchens as the models, and means
come with 95% bootstrap intervals. (D15)

## 12. Ask before spending money

Paid runs through `pizzalab.harbor_run` print a cost estimate and wait for a yes.
They refuse to start above `PIZZALAB_MAX_USD`, 500 by default.
