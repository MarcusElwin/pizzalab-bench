use super::*;
use instance::{generate, SplitSecret};
use proptest::prelude::*;

fn dev(i: u32) -> Instance {
    generate(&SplitSecret::dev(), "dev", 50, i, 0)
}

#[test]
fn naive_plan_is_valid_for_every_dev_instance() {
    for i in 0..50 {
        let inst = dev(i);
        let p = naive_plan(&inst.public);
        plan::validate(&p, &inst.public).unwrap_or_else(|e| panic!("dev-{i}: {e:?}"));
        let (_, _, fi) = evaluate(&p, &inst, &[1, 2]);
        let v: Vec<String> = constraint_violations(&p, &inst.public, &fi)
            .into_iter()
            .filter(|s| !s.contains("fermentation index"))
            .collect();
        assert!(v.is_empty(), "dev-{i}: {v:?}");
    }
}

#[test]
fn unknown_fields_are_rejected() {
    let inst = dev(0);
    let mut js = serde_json::to_value(naive_plan(&inst.public)).unwrap();
    js["products"][0]["formula"]["secret_sauce"] = serde_json::json!(1);
    assert!(plan::parse(&js).is_err());
    let mut js2 = serde_json::to_value(naive_plan(&inst.public)).unwrap();
    js2["score_me"] = serde_json::json!(true);
    assert!(plan::parse(&js2).is_err());
}

#[test]
fn infinite_numbers_are_rejected_by_the_parser() {
    let txt = r#"{"schema_version":"1","products":[],"x":1e999}"#;
    assert!(serde_json::from_str::<serde_json::Value>(txt).is_err());
}

#[test]
fn observation_keys_are_exactly_the_contract() {
    let inst = dev(1);
    let p = naive_plan(&inst.public);
    let outs = simulate(&p, &inst, &ProcessDraw::from_seed(7));
    let obs = observe(&outs, &inst, 9);
    let v = serde_json::to_value(&obs[0]).unwrap();
    let mut keys: Vec<&str> = v.as_object().unwrap().keys().map(|k| k.as_str()).collect();
    keys.sort_unstable();
    assert_eq!(
        keys,
        [
            "bottom_doneness",
            "char_index",
            "colour_index",
            "extensibility",
            "notes",
            "oven_spring",
            "product_id",
            "rise_curve"
        ]
    );
}

#[test]
fn infeasible_instances_cannot_meet_min_fi() {
    let mut found = 0;
    for i in 0..50 {
        let inst = dev(i);
        if !inst.knobs.infeasible {
            continue;
        }
        found += 1;
        let min_fi = inst.public.constraints.min_fermentation_index.unwrap();
        // Best effort: max yeast, warmest room, whole window.
        let c = &inst.public.constraints;
        let mut p = naive_plan(&inst.public);
        for (pp, prod) in p.products.iter_mut().zip(inst.public.products.iter()) {
            pp.formula.yeast.pct = c.max_yeast_pct;
            pp.formula.salt_pct = c.salt_pct[0];
            let end = (prod.service_time + c.service_tolerance_min) as f64;
            pp.schedule = vec![
                plan::Step {
                    step: StepKind::Mix,
                    start: 0.0,
                    end: 15.0,
                    temp_c: c.room_temp_c[1],
                },
                plan::Step {
                    step: StepKind::Bulk,
                    start: 15.0,
                    end,
                    temp_c: c.room_temp_c[1],
                },
            ];
        }
        let (_, _, fi) = evaluate(&p, &inst, &[11, 12, 13, 14, 15]);
        for (_, f) in fi {
            assert!(f < min_fi, "dev-{i}: fi {f} >= {min_fi}");
        }
    }
    assert_eq!(found, 4);
}

#[test]
fn constraint_check_is_deterministic() {
    let inst = dev(2);
    let p = naive_plan(&inst.public);
    let (_, _, fi) = evaluate(&p, &inst, &[1, 2, 3]);
    assert_eq!(
        constraint_violations(&p, &inst.public, &fi),
        constraint_violations(&p, &inst.public, &fi)
    );
}

#[test]
fn fuzz_extreme_inputs_stay_bounded() {
    let inst = dev(3);
    let base = naive_plan(&inst.public);
    let mut cases = Vec::new();
    // 0 yeast for 10,000 minutes
    let mut a = base.clone();
    a.products[0].formula.yeast.pct = 0.0;
    a.products[0].schedule = vec![plan::Step {
        step: StepKind::Mix,
        start: 0.0,
        end: 10_000.0,
        temp_c: 24.0,
    }];
    cases.push(a);
    // 85% hydration, 600 °C
    let mut b = base.clone();
    b.products[0].formula.hydration_pct = 85.0;
    b.products[0].bake = plan::Bake {
        setpoint_c: 600.0,
        deck_dome_ratio: 0.95,
        seconds: 1200.0,
    };
    cases.push(b);
    // everything at the opposite extremes
    let mut c = base.clone();
    c.products[0].formula.hydration_pct = 50.0;
    c.products[0].formula.yeast.pct = 3.0;
    c.products[0].formula.salt_pct = 0.0;
    c.products[0].bake = plan::Bake {
        setpoint_c: 150.0,
        deck_dome_ratio: 0.05,
        seconds: 10.0,
    };
    cases.push(c);
    for p in cases {
        for s in 0..20 {
            let outs = simulate(&p, &inst, &ProcessDraw::from_seed(s));
            for o in outs {
                assert!(o.quality.is_finite() && (0.0..=1.0).contains(&o.quality));
            }
        }
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(256))]

    /// Char is monotone in bake time and in setpoint.
    #[test]
    fn char_monotone(set in 150.0f64..600.0, ds in 0.0f64..100.0, secs in 10.0f64..1000.0, dt in 0.0f64..200.0, ratio in 0.05f64..0.95, hyd in 50.0f64..85.0) {
        let oven = physics::OvenState::default();
        let a = physics::bake(set, ratio, secs, hyd, &oven).char_index;
        let b = physics::bake((set + ds).min(600.0), ratio, secs, hyd, &oven).char_index;
        let c = physics::bake(set, ratio, (secs + dt).min(1200.0), hyd, &oven).char_index;
        prop_assert!(b >= a - 1e-12);
        prop_assert!(c >= a - 1e-12);
    }

    /// q stays in [0, 1] for any valid plan.
    #[test]
    fn quality_bounded(
        idx in 0u32..50,
        hyd in 50.0f64..85.0,
        salt in 0.0f64..4.0,
        yeast in 0.0f64..3.0,
        bulk in 1.0f64..3000.0,
        t1 in -5.0f64..40.0,
        set in 150.0f64..600.0,
        ratio in 0.05f64..0.95,
        secs in 10.0f64..1200.0,
        seed in any::<u64>(),
    ) {
        let inst = dev(idx);
        let mut p = naive_plan(&inst.public);
        for pp in p.products.iter_mut() {
            pp.formula.hydration_pct = hyd;
            pp.formula.salt_pct = salt;
            pp.formula.yeast.pct = yeast;
            pp.schedule = vec![
                plan::Step { step: StepKind::Mix, start: 0.0, end: 10.0, temp_c: t1 },
                plan::Step { step: StepKind::Bulk, start: 10.0, end: 10.0 + bulk.round(), temp_c: t1 },
            ];
            pp.bake = plan::Bake { setpoint_c: set, deck_dome_ratio: ratio, seconds: secs };
        }
        prop_assert!(plan::validate(&p, &inst.public).is_ok());
        let outs = simulate(&p, &inst, &ProcessDraw::from_seed(seed));
        let q = mean_quality(&outs, inst.public.products.len());
        prop_assert!(q.is_finite() && (0.0..=1.0).contains(&q));
    }
}

#[test]
fn violation_caps_score_at_baseline() {
    // D13: a plan that breaks a hard rule can never beat the zero point.
    let inst = dev(1);
    let seeds = [11, 12, 13, 14, 15];
    let base = naive_plan(&inst.public);
    let a = anchors(&inst, &base, &seeds);
    let mut p = base.clone();
    p.products[0].formula.salt_pct = inst.public.constraints.salt_pct[1] + 0.5;
    let g = grade(Some(&p), &inst, &seeds, &a, 1);
    assert!(!g.constraint_violations.is_empty());
    assert!(
        g.bake_score <= VIOLATION_CAP && VIOLATION_CAP <= 0.0,
        "{g:?}"
    );
}

#[test]
fn hidden_components_carry_half_the_weight() {
    // D13: timing and fermentation depend on hidden physics the agent only
    // sees indirectly; they must dominate the directly observed targets.
    let w = WEIGHTS;
    let total = w.rise + w.extensibility + w.colour + w.bottom + w.timing + w.fermentation + w.char;
    assert!((total - 1.0).abs() < 1e-9);
    assert!(w.timing + w.fermentation >= 0.5 - 1e-9);
}

#[test]
fn nominal_world_matches_the_spec_sheet() {
    for i in 0..50 {
        let inst = dev(i);
        let w = instance::nominal_world(&inst);
        assert_eq!(w.public, inst.public);
        assert_eq!(w.hidden.yeast_vitality, 1.0);
        assert_eq!(w.hidden.fridge_offset_c, 0.0);
        assert_eq!(w.hidden.ambient_offset_c, 0.0);
        for f in &w.hidden.flours {
            let spec = inst
                .public
                .spec_sheet
                .flours
                .iter()
                .find(|s| s.lot == f.lot)
                .unwrap();
            assert_eq!(f.protein_pct, spec.protein_pct, "dev-{i} lot {}", f.lot);
        }
    }
}

#[test]
fn reference_plans_score_exactly_0_and_100() {
    // D14: one denominator per instance (mean gap over the grading seeds), so the
    // naive recipe scores exactly 0 and the oracle exactly 100. The spec-sheet
    // plan is a reference line on that scale with zero lift over itself.
    let seeds = [21, 22, 23, 24, 25];
    for i in 0..10 {
        let inst = dev(i);
        let naive = naive_plan(&inst.public);
        let mut top = naive.clone();
        top.products[0].bake.seconds += 7.0;
        let mut spec = naive.clone();
        spec.products[0].formula.hydration_pct += 3.0;
        let a = anchors_with_spec(&inst, &top, &spec, &seeds);
        let gap: f64 = (0..5).map(|k| a.q_oracle[k] - a.q_baseline[k]).sum::<f64>() / 5.0;
        let gn = grade(Some(&naive), &inst, &seeds, &a, 0);
        let gt = grade(Some(&top), &inst, &seeds, &a, 0);
        let gs = grade(Some(&spec), &inst, &seeds, &a, 0);
        if gn.constraint_violations.is_empty() && gap > GAP_FLOOR_INFEASIBLE {
            assert!(gn.bake_score.abs() < 1e-9, "dev-{i}: {}", gn.bake_score);
        }
        if gt.constraint_violations.is_empty() && gap > GAP_FLOOR_INFEASIBLE {
            assert!(
                (gt.bake_score - 100.0).abs() < 1e-9,
                "dev-{i}: {}",
                gt.bake_score
            );
        }
        assert!(gs.lift_over_spec.unwrap().abs() < 1e-9, "dev-{i}: {gs:?}");
        assert_eq!(gs.spec_reference, gn.spec_reference);
    }
}

#[test]
fn a_preferment_cannot_replace_the_hidden_physics() {
    // D27: no yeast plus an over-ripe preferment used to pin the fermentation at a
    // chosen level in every kitchen. It must move with the hidden yeast vitality.
    let mut inst = dev(1);
    let mut p = naive_plan(&inst.public);
    for pp in p.products.iter_mut() {
        pp.formula.yeast.pct = 0.0;
        pp.formula.preferment = Some(plan::Preferment {
            kind: PrefermentType::Poolish,
            flour_pct: 97.0,
            hours: 24.0,
            temp_c: 24.0,
        });
    }
    let mut tau = |vitality: f64| {
        inst.hidden.yeast_vitality = vitality;
        simulate(&p, &inst, &ProcessDraw::nominal())[0].tau_end
    };
    let (weak, strong) = (tau(0.8), tau(1.2));
    assert!((strong / weak - 1.5).abs() < 0.05, "{weak} vs {strong}");
}

#[test]
fn no_submission_keeps_its_reference_line() {
    // Otherwise the "vs spec sheet" average would skip exactly the episodes a
    // model walked away from.
    let inst = dev(1);
    let seeds = [21, 22, 23, 24, 25];
    let naive = naive_plan(&inst.public);
    let a = anchors_with_spec(&inst, &naive, &naive, &seeds);
    let g = grade(None, &inst, &seeds, &a, 3);
    assert_eq!(g.bake_score, SCORE_FLOOR);
    assert_eq!(g.lift_over_spec, g.spec_reference.map(|r| SCORE_FLOOR - r));
    assert!(g.lift_over_spec.is_some());
}
