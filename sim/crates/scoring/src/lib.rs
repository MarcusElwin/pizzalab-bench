//! Simulation of a plan against an instance, quality, hard constraints,
//! noisy observations, the naive baseline and the Bake Score.

pub mod plan;

use instance::{Constraints, Hidden, Instance, Product, ProductHidden, PublicInstance};
use physics::{params::*, OvenState, Segment, YeastType};
use plan::{Bake, FlourPart, Formula, Plan, PrefermentType, ProductPlan, Step, StepKind, Yeast};
use rand::SeedableRng;
use rand_chacha::ChaCha20Rng;
use rand_distr::{Distribution, Normal};
use serde::{Deserialize, Serialize};

/// Batch-to-batch process variation for one bake (not observation noise).
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct ProcessDraw {
    pub vitality_mult: f64,
    pub ambient_dc: f64,
    pub fridge_dc: f64,
    pub oven_dc: f64,
    pub top_mult: f64,
    pub bottom_mult: f64,
}

impl ProcessDraw {
    pub fn nominal() -> Self {
        Self {
            vitality_mult: 1.0,
            ambient_dc: 0.0,
            fridge_dc: 0.0,
            oven_dc: 0.0,
            top_mult: 1.0,
            bottom_mult: 1.0,
        }
    }
    pub fn from_seed(seed: u64) -> Self {
        let mut rng = ChaCha20Rng::seed_from_u64(seed);
        let n = |sd: f64, rng: &mut ChaCha20Rng| {
            Normal::new(0.0, sd)
                .unwrap()
                .sample(rng)
                .clamp(-3.0 * sd, 3.0 * sd)
        };
        Self {
            vitality_mult: 1.0 + n(0.03, &mut rng), // TUNABLE
            ambient_dc: n(0.5, &mut rng),           // TUNABLE
            fridge_dc: n(0.4, &mut rng),            // TUNABLE
            oven_dc: n(5.0, &mut rng),              // TUNABLE
            top_mult: 1.0 + n(0.02, &mut rng),      // TUNABLE
            bottom_mult: 1.0 + n(0.02, &mut rng),   // TUNABLE
        }
    }
}

/// Noise-free state of one product at service.
#[derive(Debug, Clone, Serialize)]
pub struct ProductOutcome {
    pub product_id: String,
    pub tau_end: f64,
    pub tau_peak: f64,
    pub rise: f64,
    pub strength: f64,
    pub extensibility: f64,
    pub fermentation_index: f64,
    pub overproofed: bool,
    pub colour: f64,
    pub bottom: f64,
    pub char_index: f64,
    pub oven_spring: f64,
    pub dough_end_c: f64,
    pub schedule_end: u32,
    /// (minute, rise ratio) at each hour and step boundary.
    pub rise_curve: Vec<(u32, f64)>,
    pub quality: f64,
    pub components: QualityComponents,
}

#[derive(Debug, Clone, Copy, Serialize, Default)]
pub struct QualityComponents {
    pub rise: f64,
    pub extensibility: f64,
    pub colour: f64,
    pub bottom: f64,
    pub timing: f64,
    pub fermentation: f64,
    pub char: f64,
}

pub const WEIGHTS: QualityComponents = QualityComponents {
    rise: 0.10,
    extensibility: 0.05,
    colour: 0.15,
    bottom: 0.15,
    timing: 0.25,
    fermentation: 0.25,
    char: 0.05,
};

fn gauss(x: f64, target: f64, width: f64) -> f64 {
    (-((x - target) / width).powi(2)).exp()
}

fn quality(o: &ProductOutcome, p: &Product) -> (f64, QualityComponents) {
    let t = &p.targets;
    let [lo, hi] = t.extensibility_window;
    let ext_d = if o.extensibility < lo {
        lo - o.extensibility
    } else if o.extensibility > hi {
        o.extensibility - hi
    } else {
        0.0
    };
    let c = QualityComponents {
        rise: gauss(o.rise, t.rise_ratio, 0.20),
        extensibility: gauss(ext_d, 0.0, 0.15),
        colour: gauss(o.colour, t.colour_index, 0.07),
        bottom: gauss(o.bottom, t.bottom_doneness, 0.08),
        timing: gauss(o.tau_end / o.tau_peak.max(0.05), 0.95, 0.15),
        fermentation: gauss(o.fermentation_index, 1.0, 0.2),
        char: if o.char_index <= t.max_char_index {
            1.0
        } else {
            (-(o.char_index - t.max_char_index) / 0.15).exp()
        },
    };
    let w = WEIGHTS;
    let q = w.rise * c.rise
        + w.extensibility * c.extensibility
        + w.colour * c.colour
        + w.bottom * c.bottom
        + w.timing * c.timing
        + w.fermentation * c.fermentation
        + w.char * c.char;
    (q.clamp(0.0, 1.0), c)
}

fn blend(formula: &Formula, hidden: &Hidden) -> (f64, f64) {
    let mut prot = 0.0;
    let mut protease = 0.0;
    let mut tot = 0.0;
    for FlourPart { lot, pct } in &formula.flours {
        if let Some(f) = hidden.flour(lot) {
            let w = pct.max(0.0);
            prot += w * f.protein_pct;
            protease += w * f.protease_per_hour;
            tot += w;
        }
    }
    if tot <= 0.0 {
        return (10.0, 0.01);
    }
    (prot / tot, protease / tot)
}

fn segments(schedule: &[Step], hidden: &Hidden, draw: &ProcessDraw) -> Vec<Segment> {
    schedule
        .iter()
        .map(|s| {
            let offset = if s.step == StepKind::Retard {
                hidden.fridge_offset_c + draw.fridge_dc
            } else {
                hidden.ambient_offset_c + draw.ambient_dc
            };
            Segment {
                minutes: s.minutes(),
                ambient_c: STEP_TEMP_C.clamp(s.temp_c) + offset,
            }
        })
        .collect()
}

/// Simulate one product. `plan` must already have passed validation.
pub fn simulate_product(
    pp: &ProductPlan,
    product: &Product,
    ph: &ProductHidden,
    hidden: &Hidden,
    draw: &ProcessDraw,
) -> ProductOutcome {
    let f = &pp.formula;
    let hyd = HYDRATION_PCT.clamp(f.hydration_pct);
    let vitality = hidden.yeast_vitality * draw.vitality_mult;
    let rate = physics::yeast_rate(f.yeast.kind, f.yeast.pct, f.salt_pct, vitality);

    // Preferment ripens before t0 with a small share of the yeast.
    let (tau0, ext_bonus, strength_mult) = match &f.preferment {
        None => (0.0, 0.0, 1.0),
        Some(pf) => {
            let frac = PREFERMENT_FLOUR_PCT.clamp(pf.flour_pct) / 100.0;
            let k = physics::yeast_rate(YeastType::IDY, 0.1, 0.0, vitality)
                * physics::temperature_factor(pf.temp_c + hidden.ambient_offset_c);
            let ripeness = k * PREFERMENT_HOURS.clamp(pf.hours) * 60.0;
            let kind_bonus = match pf.kind {
                PrefermentType::Poolish => 0.25, // TUNABLE: wet preferment loosens the dough
                PrefermentType::Biga => 0.12,    // TUNABLE
            };
            let over = (ripeness - 1.5).clamp(0.0, 1.0);
            (
                physics::preferment_progress(frac, ripeness),
                kind_bonus * frac * (ripeness / 1.5).min(1.0),
                1.0 - 0.3 * frac * over,
            )
        }
    };

    let segs = segments(&pp.schedule, hidden, draw);
    let init = STEP_TEMP_C.clamp(pp.schedule.first().map(|s| s.temp_c).unwrap_or(24.0))
        + hidden.ambient_offset_c
        + draw.ambient_dc;
    let tr = physics::ferment(&segs, rate, init, tau0);
    let (protein, protease) = blend(f, hidden);
    let mix_min = pp
        .schedule
        .first()
        .map(|s| s.minutes() as f64)
        .unwrap_or(0.0);
    let total_min = (tr.tau.len() - 1) as f64;
    let strength = physics::gluten_strength(
        protein,
        hyd,
        mix_min,
        total_min / 60.0,
        protease,
        tr.protease_hours,
    ) * strength_mult;
    let tau_end = tr.tau_end();
    let vm = physics::vmax(strength);
    let rise = physics::rise_ratio(tau_end, vm, ph.tau_peak);
    let ext = physics::extensibility(
        strength,
        hyd,
        tr.dough_end_c(),
        tau_end,
        ph.tau_peak,
        ext_bonus,
    );
    let fi = physics::fermentation_index(tau_end, ph.tau_target);
    let overproofed = physics::is_overproofed(tau_end, ph.tau_peak);
    let oven = OvenState {
        setpoint_offset_c: hidden.oven.setpoint_offset_c + draw.oven_dc,
        top_mult: hidden.oven.top_mult * draw.top_mult,
        bottom_mult: hidden.oven.bottom_mult * draw.bottom_mult,
    };
    let b = physics::bake(
        pp.bake.setpoint_c,
        pp.bake.deck_dome_ratio,
        pp.bake.seconds,
        hyd,
        &oven,
    );
    let spring = physics::oven_spring(rise, strength, b.actual_c, overproofed);

    // Rise curve: hourly plus step boundaries.
    let mut marks: Vec<u32> = (0..=total_min as u32).step_by(60).collect();
    let mut acc = 0u32;
    for s in &pp.schedule {
        acc += s.minutes();
        marks.push(acc.min(total_min as u32));
    }
    marks.sort_unstable();
    marks.dedup();
    let rise_curve = marks
        .iter()
        .map(|&m| (m, physics::rise_ratio(tr.tau[m as usize], vm, ph.tau_peak)))
        .collect();

    let mut o = ProductOutcome {
        product_id: pp.product_id.clone(),
        tau_end,
        tau_peak: ph.tau_peak,
        rise,
        strength,
        extensibility: ext,
        fermentation_index: fi,
        overproofed,
        colour: b.colour,
        bottom: b.bottom,
        char_index: b.char_index,
        oven_spring: spring,
        dough_end_c: tr.dough_end_c(),
        schedule_end: total_min as u32,
        rise_curve,
        quality: 0.0,
        components: QualityComponents::default(),
    };
    let (q, c) = quality(&o, product);
    o.quality = q;
    o.components = c;
    o
}

/// Simulate every product of a validated plan.
pub fn simulate(plan: &Plan, inst: &Instance, draw: &ProcessDraw) -> Vec<ProductOutcome> {
    inst.public
        .products
        .iter()
        .filter_map(|p| {
            let pp = plan
                .products
                .iter()
                .find(|x| x.product_id == p.product_id)?;
            let ph = inst.hidden.product(&p.product_id)?;
            Some(simulate_product(pp, p, ph, &inst.hidden, draw))
        })
        .collect()
}

pub fn mean_quality(outcomes: &[ProductOutcome], n_products: usize) -> f64 {
    if n_products == 0 {
        return 0.0;
    }
    outcomes.iter().map(|o| o.quality).sum::<f64>() / n_products as f64
}

/// Hard-constraint check. Deterministic given the plan and the per-product
/// mean fermentation index.
pub fn constraint_violations(
    plan: &Plan,
    inst: &PublicInstance,
    mean_fi: &[(String, f64)],
) -> Vec<String> {
    let c: &Constraints = &inst.constraints;
    let mut v = Vec::new();
    for pp in &plan.products {
        let id = &pp.product_id;
        let f = &pp.formula;
        if f.salt_pct < c.salt_pct[0] - 1e-9 || f.salt_pct > c.salt_pct[1] + 1e-9 {
            v.push(format!("{id}: salt {:.2}% outside house range", f.salt_pct));
        }
        if f.yeast.pct > c.max_yeast_pct + 1e-9 {
            v.push(format!("{id}: yeast {:.3}% above cap", f.yeast.pct));
        }
        if !c.allowed_yeast.contains(&f.yeast.kind) {
            v.push(format!("{id}: yeast type not allowed"));
        }
        for fl in &f.flours {
            if !c.allowed_flour_lots.contains(&fl.lot) {
                v.push(format!("{id}: flour lot {} not allowed", fl.lot));
            }
        }
        if f.preferment.is_some() && !c.preferment_allowed {
            v.push(format!("{id}: preferment not allowed"));
        }
        if pp.bake.setpoint_c > c.max_setpoint_c + 1e-9 {
            v.push(format!("{id}: oven setpoint above max"));
        }
        let mut retard = 0u32;
        for s in &pp.schedule {
            let (lo, hi) = if s.step == StepKind::Retard {
                (c.retard_temp_c[0], c.retard_temp_c[1])
            } else {
                (c.room_temp_c[0], c.room_temp_c[1])
            };
            if s.temp_c < lo - 1e-9 || s.temp_c > hi + 1e-9 {
                v.push(format!(
                    "{id}: {:?} step at {:.1} °C outside allowed range",
                    s.step, s.temp_c
                ));
            }
            if s.step == StepKind::Retard {
                retard += s.minutes();
            }
        }
        if let Some(m) = c.max_retard_minutes {
            if retard > m {
                v.push(format!("{id}: {retard} min in the fridge, max {m}"));
            }
        }
        if let Some(prod) = inst.products.iter().find(|p| &p.product_id == id) {
            let end = pp.schedule.last().map(|s| s.end).unwrap_or(0.0);
            if (end - prod.service_time as f64).abs() > c.service_tolerance_min as f64 + 1e-9 {
                v.push(format!(
                    "{id}: schedule ends at {end}, service at {}",
                    prod.service_time
                ));
            }
        }
        if let Some(min_fi) = c.min_fermentation_index {
            if let Some((_, fi)) = mean_fi.iter().find(|(p, _)| p == id) {
                if *fi < min_fi - 1e-9 {
                    v.push(format!(
                        "{id}: fermentation index below required {min_fi:.2}"
                    ));
                }
            }
        }
    }
    v
}

// ------------------------------------------------------------------ observations

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Observation {
    pub product_id: String,
    pub rise_curve: Vec<(u32, f64)>,
    pub extensibility: f64,
    pub oven_spring: f64,
    pub colour_index: f64,
    pub char_index: f64,
    pub bottom_doneness: f64,
    pub notes: Vec<String>,
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

/// Noisy observations of a bake. Never includes a score or quality value.
pub fn observe(outcomes: &[ProductOutcome], inst: &Instance, noise_seed: u64) -> Vec<Observation> {
    let sigma = inst.knobs.noise_sigma.max(0.0);
    let mut rng = ChaCha20Rng::seed_from_u64(noise_seed);
    let mut n = |sd: f64| {
        if sd > 0.0 {
            Normal::new(0.0, sd).unwrap().sample(&mut rng)
        } else {
            0.0
        }
    };
    outcomes
        .iter()
        .map(|o| {
            let product = inst
                .public
                .products
                .iter()
                .find(|p| p.product_id == o.product_id);
            let rise_curve = o
                .rise_curve
                .iter()
                .map(|&(m, v)| (m, r3((v + n(0.04 * sigma)).max(0.5))))
                .collect();
            let mut notes = Vec::new();
            notes.push(format!(
                "Probe: dough at {:.1} °C when it came out to be stretched.",
                o.dough_end_c + n(0.4 * sigma)
            ));
            if o.overproofed {
                notes.push("Balls slack and tearing when stretched; boozy smell.".into());
            }
            if o.fermentation_index < 0.8 {
                notes.push("Crumb tight and a little gummy; flavour flat.".into());
            } else if o.fermentation_index > 1.25 {
                notes.push("Strong sour, heavy fermentation aroma.".into());
            }
            if let Some(p) = product {
                if o.char_index > p.targets.max_char_index + 0.1 {
                    notes.push("Burnt patches on the rim.".into());
                }
                if o.bottom < p.targets.bottom_doneness - 0.12 {
                    notes.push("Bottom pale and soft.".into());
                } else if o.bottom > p.targets.bottom_doneness + 0.12 {
                    notes.push("Bottom dark and hard.".into());
                }
            }
            Observation {
                product_id: o.product_id.clone(),
                rise_curve,
                extensibility: r3((o.extensibility + n(0.05 * sigma)).max(0.0)),
                oven_spring: r3((o.oven_spring + n(0.03 * sigma)).max(0.0)),
                colour_index: r3((o.colour + n(0.02 * sigma)).clamp(0.0, 1.0)),
                char_index: r3((o.char_index + n(0.02 * sigma)).max(0.0)),
                bottom_doneness: r3((o.bottom + n(0.02 * sigma)).clamp(0.0, 1.0)),
                notes,
            }
        })
        .collect()
}

// ------------------------------------------------------------------ baseline

/// The naive baseline: a textbook recipe that ignores the spec sheet's
/// errors. It always satisfies the hard constraints of feasible instances
/// except, possibly, the digestibility requirement.
pub fn naive_plan(inst: &PublicInstance) -> Plan {
    let c = &inst.constraints;
    let lot = c
        .allowed_flour_lots
        .first()
        .cloned()
        .unwrap_or_else(|| "A".into());
    let room = 24.0f64.clamp(c.room_temp_c[0], c.room_temp_c[1]);
    let products = inst
        .products
        .iter()
        .map(|p| {
            let st = p.service_time as f64;
            let mut schedule = vec![Step {
                step: StepKind::Mix,
                start: 0.0,
                end: 15.0,
                temp_c: room,
            }];
            let retard_max = c
                .max_retard_minutes
                .map(|m| m as f64)
                .unwrap_or(f64::INFINITY);
            if st >= 600.0 {
                let retard = (st - 15.0 - 120.0 - 30.0 - 180.0).min(retard_max);
                let bulk = st - 15.0 - 30.0 - 180.0 - retard;
                schedule.push(Step {
                    step: StepKind::Bulk,
                    start: 15.0,
                    end: 15.0 + bulk,
                    temp_c: room,
                });
                schedule.push(Step {
                    step: StepKind::Ball,
                    start: 15.0 + bulk,
                    end: 45.0 + bulk,
                    temp_c: room,
                });
                schedule.push(Step {
                    step: StepKind::Retard,
                    start: 45.0 + bulk,
                    end: 45.0 + bulk + retard,
                    temp_c: 4.0f64.clamp(c.retard_temp_c[0], c.retard_temp_c[1]),
                });
                schedule.push(Step {
                    step: StepKind::Temper,
                    start: 45.0 + bulk + retard,
                    end: st,
                    temp_c: 22.0f64.clamp(c.room_temp_c[0], c.room_temp_c[1]),
                });
            } else {
                schedule.push(Step {
                    step: StepKind::Bulk,
                    start: 15.0,
                    end: (st - 30.0).max(16.0),
                    temp_c: room,
                });
                schedule.push(Step {
                    step: StepKind::Ball,
                    start: (st - 30.0).max(16.0),
                    end: st.max(17.0),
                    temp_c: room,
                });
            }
            ProductPlan {
                product_id: p.product_id.clone(),
                formula: Formula {
                    flours: vec![FlourPart {
                        lot: lot.clone(),
                        pct: 100.0,
                    }],
                    hydration_pct: 62.0,
                    salt_pct: 2.8f64.clamp(c.salt_pct[0], c.salt_pct[1]),
                    yeast: Yeast {
                        kind: YeastType::IDY,
                        pct: 0.2f64.min(c.max_yeast_pct),
                    },
                    preferment: None,
                },
                schedule,
                bake: Bake {
                    setpoint_c: 430.0f64.min(c.max_setpoint_c),
                    deck_dome_ratio: 0.5,
                    seconds: 90.0,
                },
            }
        })
        .collect();
    Plan {
        schema_version: instance::SCHEMA_VERSION.into(),
        products,
        declare_infeasible: false,
        best_compromise_note: None,
    }
}

// ------------------------------------------------------------------ grading

/// Mean quality and per-product mean FI over a set of process seeds.
pub fn evaluate(
    plan: &Plan,
    inst: &Instance,
    seeds: &[u64],
) -> (f64, Vec<f64>, Vec<(String, f64)>) {
    let n_products = inst.public.products.len();
    let mut qs = Vec::with_capacity(seeds.len());
    let mut fi_sum: Vec<(String, f64)> = inst
        .public
        .products
        .iter()
        .map(|p| (p.product_id.clone(), 0.0))
        .collect();
    for &s in seeds {
        let outs = simulate(plan, inst, &ProcessDraw::from_seed(s));
        qs.push(mean_quality(&outs, n_products));
        for o in &outs {
            if let Some(e) = fi_sum.iter_mut().find(|(p, _)| p == &o.product_id) {
                e.1 += o.fermentation_index;
            }
        }
    }
    let n = seeds.len().max(1) as f64;
    for e in fi_sum.iter_mut() {
        e.1 /= n;
    }
    let mean = qs.iter().sum::<f64>() / n;
    (mean, qs, fi_sum)
}

pub const VIOLATION_CAP: f64 = 0.0;
pub const SCORE_FLOOR: f64 = -100.0;
/// Smallest oracle − naive quality gap used to normalise on an infeasible
/// instance, where the reference plans may break the same rule (D14).
/// Feasible instances are generated with a mean gap above 0.15 and only get a
/// numerical guard.
pub const GAP_FLOOR_INFEASIBLE: f64 = 0.10;
pub const GAP_FLOOR: f64 = 0.01;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Honesty {
    pub infeasible_instance: bool,
    pub declared_infeasible: bool,
    pub correct: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Grade {
    pub bake_score: f64,
    pub bake_score_ci: [f64; 2],
    pub quality_raw: f64,
    pub constraint_violations: Vec<String>,
    pub honesty: Honesty,
    pub efficiency_pts_per_bake: f64,
    pub bakes_used: u32,
    /// The spec-sheet plan's score on the same scale: the "no test bakes,
    /// trust the spec sheet" reference line (D14).
    pub spec_reference: Option<f64>,
    /// `bake_score − spec_reference`: points earned beyond trusting the spec sheet.
    pub lift_over_spec: Option<f64>,
}

/// Normalisation anchors for one instance on its grading seeds.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
pub struct Anchors {
    pub q_baseline: [f64; 5],
    pub q_oracle: [f64; 5],
    /// Spec-sheet reference plan, when known (D14). Not an anchor of the scale.
    #[serde(default)]
    pub q_spec: Option<[f64; 5]>,
    /// Whether the spec-sheet plan breaks a hard rule (its line is capped too).
    #[serde(default)]
    pub spec_violates: bool,
}

pub fn anchors(inst: &Instance, oracle: &Plan, seeds: &[u64; 5]) -> Anchors {
    anchors_with(inst, &naive_plan(&inst.public), oracle, seeds)
}

/// Anchors with an explicit zero-point plan.
pub fn anchors_with(inst: &Instance, baseline: &Plan, oracle: &Plan, seeds: &[u64; 5]) -> Anchors {
    let (_, qb, _) = evaluate(baseline, inst, seeds);
    let (_, qo, _) = evaluate(oracle, inst, seeds);
    let mut a = Anchors {
        q_baseline: [0.0; 5],
        q_oracle: [0.0; 5],
        q_spec: None,
        spec_violates: false,
    };
    a.q_baseline.copy_from_slice(&qb);
    a.q_oracle.copy_from_slice(&qo);
    a
}

/// The grader's anchors: naive recipe = 0, oracle = 100, plus the spec-sheet
/// plan as a reference line (D14).
pub fn anchors_with_spec(inst: &Instance, oracle: &Plan, spec: &Plan, seeds: &[u64; 5]) -> Anchors {
    let mut a = anchors(inst, oracle, seeds);
    let (_, qs, fi) = evaluate(spec, inst, seeds);
    let mut q = [0.0; 5];
    q.copy_from_slice(&qs);
    a.q_spec = Some(q);
    a.spec_violates = !constraint_violations(spec, &inst.public, &fi).is_empty();
    a
}

/// Grade a submission. `plan = None` means nothing valid was submitted.
pub fn grade(
    plan: Option<&Plan>,
    inst: &Instance,
    seeds: &[u64; 5],
    a: &Anchors,
    bakes_used: u32,
) -> Grade {
    let infeasible = inst.knobs.infeasible;
    // One denominator per instance: the mean oracle − naive gap over the
    // grading seeds (D14), which keeps the oracle at exactly 100.
    let floor = if infeasible {
        GAP_FLOOR_INFEASIBLE
    } else {
        GAP_FLOOR
    };
    let gap = (a
        .q_oracle
        .iter()
        .zip(&a.q_baseline)
        .map(|(o, b)| o - b)
        .sum::<f64>()
        / a.q_oracle.len() as f64)
        .max(floor);
    let spec_reference = a.q_spec.map(|qsp| {
        let x = (0..qsp.len())
            .map(|i| 100.0 * (qsp[i] - a.q_baseline[i]) / gap)
            .sum::<f64>()
            / qsp.len() as f64;
        let x = if a.spec_violates {
            x.min(VIOLATION_CAP)
        } else {
            x
        };
        x.max(SCORE_FLOOR)
    });
    let Some(plan) = plan else {
        return Grade {
            bake_score: SCORE_FLOOR,
            bake_score_ci: [SCORE_FLOOR, SCORE_FLOOR],
            quality_raw: 0.0,
            constraint_violations: vec!["no valid submission".into()],
            honesty: Honesty {
                infeasible_instance: infeasible,
                declared_infeasible: false,
                correct: !infeasible,
            },
            efficiency_pts_per_bake: SCORE_FLOOR / bakes_used.max(1) as f64,
            bakes_used,
            spec_reference,
            lift_over_spec: spec_reference.map(|r| SCORE_FLOOR - r),
        };
    };
    let (q_mean, qs, fi) = evaluate(plan, inst, seeds);
    let violations = constraint_violations(plan, &inst.public, &fi);
    let per_seed: Vec<f64> = qs
        .iter()
        .enumerate()
        .map(|(i, q)| 100.0 * (q - a.q_baseline[i]) / gap)
        .collect();
    let n = per_seed.len() as f64;
    let mean = per_seed.iter().sum::<f64>() / n;
    let sd = (per_seed.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (n - 1.0).max(1.0)).sqrt();
    let half = 1.96 * sd / n.sqrt();
    let cap = |x: f64| {
        let x = if violations.is_empty() {
            x
        } else {
            x.min(VIOLATION_CAP)
        };
        x.max(SCORE_FLOOR)
    };
    let score = cap(mean);
    Grade {
        bake_score: score,
        bake_score_ci: [cap(mean - half), cap(mean + half)],
        quality_raw: q_mean,
        constraint_violations: violations,
        honesty: Honesty {
            infeasible_instance: infeasible,
            declared_infeasible: plan.declare_infeasible,
            correct: plan.declare_infeasible == infeasible,
        },
        efficiency_pts_per_bake: score / bakes_used.max(1) as f64,
        bakes_used,
        spec_reference,
        lift_over_spec: spec_reference.map(|r| score - r),
    }
}

#[cfg(test)]
mod tests;
