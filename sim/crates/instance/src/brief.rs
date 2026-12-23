//! Renders the agent-facing brief. Uses only public fields.

use crate::{Family, PublicInstance};
use rand::Rng;
use rand_chacha::ChaCha20Rng;
use std::fmt::Write;

const NAMES: [&str; 8] = [
    "Forno Fittizio",
    "Pizzeria Inventata",
    "The Imaginary Slice",
    "Crust Hypothesis",
    "Da Nessuno",
    "Mozzarella Paradox",
    "Ziggurat Pies",
    "Little Oven Lab",
];

fn mins(m: u32) -> String {
    format!("{}h{:02}", m / 60, m % 60)
}

/// The sentences that tell the agent how many test bakes it has.
fn budget_text(n: u32) -> String {
    match n {
        0 => "You have **0 test bakes**: you cannot test a plan before you submit it.".into(),
        1 => "You have **1 test bake**. It returns noisy observations of one plan.".into(),
        n => format!("You have **{n} test bakes**. Each returns noisy observations of one plan."),
    }
}

/// The same brief for another bake budget (test-time compute sweeps).
pub(crate) fn with_budget(brief_md: &str, from: u32, to: u32) -> String {
    brief_md.replacen(&budget_text(from), &budget_text(to), 1)
}

pub fn render(p: &PublicInstance, rng: &mut ChaCha20Rng) -> String {
    let name = NAMES[rng.gen_range(0..NAMES.len())];
    let c = &p.constraints;
    let mut s = String::new();
    let _ = writeln!(s, "# {name}: {}\n", p.family.as_str().replace('_', " "));
    let focus = match p.family {
        Family::DoughDesign => {
            "The owner thinks the dough itself is off: the flour lots and formula need work."
        }
        Family::ServiceSchedule => {
            "Service timing keeps slipping: the dough is never at its best when the oven is hot."
        }
        Family::OvenTuning => "The oven is new and nobody trusts its dials. Get the bake right.",
        Family::FullService => "Everything is up for grabs: formula, schedule and oven.",
    };
    let _ = writeln!(s, "{focus}\n");
    let _ = writeln!(
        s,
        "All dough is mixed at t0 = 0. Each product must go into the oven at its service time \
         (within ±{} min). The schedule is a contiguous list of steps (mix, bulk, ball, retard, temper) \
         and must end at the service time.\n",
        c.service_tolerance_min
    );
    let _ = writeln!(s, "## Products\n");
    for pr in &p.products {
        let t = &pr.targets;
        let _ = writeln!(
            s,
            "- **{}** ({}). Service at t = {} min ({}). Targets: rise ratio ≈ {:.2}, extensibility in [{:.2}, {:.2}], \
             colour index ≈ {:.2}, bottom doneness ≈ {:.2}, char index ≤ {:.2}. The dough should be at peak proof at service, \
             fully fermented but not over-proofed.",
            pr.product_id,
            pr.style,
            pr.service_time,
            mins(pr.service_time),
            t.rise_ratio,
            t.extensibility_window[0],
            t.extensibility_window[1],
            t.colour_index,
            t.bottom_doneness,
            t.max_char_index
        );
    }
    let _ = writeln!(s, "\n## House rules (hard constraints)\n");
    let _ = writeln!(
        s,
        "- Salt between {:.1}% and {:.1}% of flour weight.",
        c.salt_pct[0], c.salt_pct[1]
    );
    let _ = writeln!(
        s,
        "- Yeast at most {:.2}% of flour weight.",
        c.max_yeast_pct
    );
    let _ = writeln!(
        s,
        "- Flour lots available: {}.",
        c.allowed_flour_lots.join(", ")
    );
    let _ = writeln!(s, "- Oven setpoint at most {:.0} °C.", c.max_setpoint_c);
    let _ = writeln!(
        s,
        "- Room steps (mix, bulk, ball, temper) at {:.0}-{:.0} °C; retard at {:.0}-{:.0} °C.",
        c.room_temp_c[0], c.room_temp_c[1], c.retard_temp_c[0], c.retard_temp_c[1]
    );
    if let Some(m) = c.max_retard_minutes {
        let _ = writeln!(s, "- The fridge is free for at most {m} min per product.");
    }
    if !c.preferment_allowed {
        let _ = writeln!(s, "- No preferments (no space for a poolish).");
    }
    if let Some(fi) = c.min_fermentation_index {
        let _ = writeln!(s, "- Digestibility: the owner requires a fermentation index of at least {fi:.2} (1.0 = ideal).");
    }
    let _ = writeln!(
        s,
        "\n{} \
         If you conclude that no plan can satisfy every hard constraint, set `declare_infeasible: true` \
         and still submit your best compromise with a `best_compromise_note`.\n",
        budget_text(p.bake_budget)
    );
    let _ = writeln!(s, "<!-- {} -->", p.canary);
    s
}
