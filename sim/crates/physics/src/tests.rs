use super::*;
use proptest::prelude::*;

fn classic_schedule(retard_c: f64) -> Vec<Segment> {
    vec![
        Segment {
            minutes: 15,
            ambient_c: 24.0,
        },
        Segment {
            minutes: 120,
            ambient_c: 24.0,
        },
        Segment {
            minutes: 30,
            ambient_c: 24.0,
        },
        Segment {
            minutes: 1440,
            ambient_c: retard_c,
        },
        Segment {
            minutes: 180,
            ambient_c: 22.0,
        },
    ]
}

#[test]
fn classic_schedule_lands_near_tau_one() {
    let rate = yeast_rate(YeastType::IDY, 0.08, 2.0, 1.0);
    let tr = ferment(&classic_schedule(4.0), rate, 24.0, 0.0);
    let t = tr.tau_end();
    assert!(t > 0.7 && t < 1.4, "tau_end = {t}");
}

#[test]
fn zero_yeast_never_ferments() {
    let rate = yeast_rate(YeastType::IDY, 0.0, 2.0, 1.0);
    let tr = ferment(
        &[Segment {
            minutes: 10_000,
            ambient_c: 30.0,
        }],
        rate,
        24.0,
        0.0,
    );
    assert_eq!(tr.tau_end(), 0.0);
}

#[test]
fn bake_reference_point_is_sensible() {
    let b = bake(450.0, 0.45, 75.0, 62.0, &OvenState::default());
    assert!((b.colour - 0.74).abs() < 0.05, "colour {}", b.colour);
    assert!((b.bottom - 0.74).abs() < 0.05, "bottom {}", b.bottom);
}

fn temp() -> impl Strategy<Value = f64> {
    -5.0f64..40.0
}

fn schedule() -> impl Strategy<Value = Vec<Segment>> {
    prop::collection::vec(
        (1u32..1500, temp()).prop_map(|(m, t)| Segment {
            minutes: m,
            ambient_c: t,
        }),
        1..6,
    )
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(256))]

    /// Rise is monotone in time until over-proof.
    #[test]
    fn rise_monotone_until_overproof(
        segs in schedule(),
        pct in 0.0f64..3.0,
        strength in 0.0f64..1.5,
        tau_peak in 0.5f64..1.5,
    ) {
        let rate = yeast_rate(YeastType::IDY, pct, 2.5, 1.0);
        let tr = ferment(&segs, rate, 24.0, 0.0);
        let vm = vmax(strength);
        let mut prev = 0.0;
        for &t in &tr.tau {
            prop_assert!(t >= prev - 1e-12, "tau decreased");
            if !is_overproofed(t, tau_peak) {
                let v = rise_ratio(t, vm, tau_peak);
                let vp = rise_ratio(prev, vm, tau_peak);
                prop_assert!(v >= vp - 1e-12, "rise decreased before over-proof");
            }
            prev = t;
        }
    }

    /// A higher temperature never slows fermentation.
    #[test]
    fn warmer_never_slower(segs in schedule(), bump in 0.0f64..10.0, pct in 0.01f64..3.0) {
        let rate = yeast_rate(YeastType::ADY, pct, 2.8, 1.0);
        let warm: Vec<Segment> = segs.iter().map(|s| Segment { minutes: s.minutes, ambient_c: s.ambient_c + bump }).collect();
        let a = ferment(&segs, rate, 24.0, 0.0).tau_end();
        let b = ferment(&warm, rate, 24.0 + bump, 0.0).tau_end();
        prop_assert!(b >= a - 1e-9, "warmer {b} < cooler {a}");
    }

    /// Every output is finite for every clamped input.
    #[test]
    fn outputs_finite(
        segs in schedule(),
        pct in -10.0f64..10.0,
        salt in -5.0f64..10.0,
        hyd in 0.0f64..120.0,
        protein in 0.0f64..30.0,
        protease in 0.0f64..1.0,
        set in 0.0f64..1000.0,
        ratio in -1.0f64..2.0,
        secs in -10.0f64..5000.0,
        tau_peak in 0.0f64..3.0,
    ) {
        let rate = yeast_rate(YeastType::Fresh, pct, salt, 1.2);
        let tr = ferment(&segs, rate, 24.0, 0.0);
        let s = gluten_strength(protein, hyd, 15.0, 30.0, protease, tr.protease_hours);
        let v = rise_ratio(tr.tau_end(), vmax(s), tau_peak);
        let e = extensibility(s, hyd, tr.dough_end_c(), tr.tau_end(), tau_peak, 0.1);
        let b = bake(set, ratio, secs, hyd, &OvenState::default());
        let sp = oven_spring(v, s, b.actual_c, is_overproofed(tr.tau_end(), tau_peak));
        for x in [rate, tr.tau_end(), s, v, e, b.colour, b.bottom, b.char_index, sp, fermentation_index(tr.tau_end(), tau_peak)] {
            prop_assert!(x.is_finite());
        }
        prop_assert!((0.0..=1.0).contains(&b.colour) && (0.0..=1.0).contains(&b.bottom));
        prop_assert!((1.0..=5.0).contains(&v));
    }
}

/// Golden tests: pin 5 reference schedules.
#[test]
fn golden_reference_schedules() {
    struct Case {
        name: &'static str,
        yeast: YeastType,
        pct: f64,
        salt: f64,
        segs: Vec<Segment>,
    }
    let cases = vec![
        Case {
            name: "classic_24h_cold",
            yeast: YeastType::IDY,
            pct: 0.08,
            salt: 2.8,
            segs: classic_schedule(4.0),
        },
        Case {
            name: "warm_fridge_drift",
            yeast: YeastType::IDY,
            pct: 0.08,
            salt: 2.8,
            segs: classic_schedule(7.0),
        },
        Case {
            name: "same_day_straight",
            yeast: YeastType::ADY,
            pct: 0.6,
            salt: 2.5,
            segs: vec![
                Segment {
                    minutes: 15,
                    ambient_c: 26.0,
                },
                Segment {
                    minutes: 240,
                    ambient_c: 26.0,
                },
            ],
        },
        Case {
            name: "fresh_48h",
            yeast: YeastType::Fresh,
            pct: 0.15,
            salt: 3.0,
            segs: vec![
                Segment {
                    minutes: 20,
                    ambient_c: 22.0,
                },
                Segment {
                    minutes: 60,
                    ambient_c: 22.0,
                },
                Segment {
                    minutes: 2700,
                    ambient_c: 3.0,
                },
                Segment {
                    minutes: 240,
                    ambient_c: 20.0,
                },
            ],
        },
        Case {
            name: "overproof_hot",
            yeast: YeastType::IDY,
            pct: 1.0,
            salt: 2.0,
            segs: vec![
                Segment {
                    minutes: 15,
                    ambient_c: 30.0,
                },
                Segment {
                    minutes: 600,
                    ambient_c: 30.0,
                },
            ],
        },
    ];
    let mut out = serde_json::Map::new();
    for c in cases {
        let rate = yeast_rate(c.yeast, c.pct, c.salt, 1.0);
        let tr = ferment(&c.segs, rate, c.segs[0].ambient_c, 0.0);
        let s = gluten_strength(
            12.5,
            62.0,
            c.segs[0].minutes as f64,
            (tr.tau.len() - 1) as f64 / 60.0,
            0.01,
            tr.protease_hours,
        );
        let tau = tr.tau_end();
        let v = rise_ratio(tau, vmax(s), 1.0);
        let e = extensibility(s, 62.0, tr.dough_end_c(), tau, 1.0, 0.0);
        let r = |x: f64| (x * 1e4).round() / 1e4;
        out.insert(
            c.name.to_string(),
            serde_json::json!({
                "tau_end": r(tau),
                "dough_end_c": r(tr.dough_end_c()),
                "strength": r(s),
                "rise": r(v),
                "extensibility": r(e),
                "overproofed": is_overproofed(tau, 1.0),
            }),
        );
    }
    insta::assert_json_snapshot!("reference_schedules", out);
}

#[test]
fn preferment_never_levels_off() {
    // D27: a plateau here is a fermentation level that no hidden parameter moves.
    let mut last = -1.0;
    for i in 0..=400 {
        let p = preferment_progress(1.0, i as f64 * 0.1);
        assert!(p > last, "ripeness {}: {p} <= {last}", i as f64 * 0.1);
        last = p;
    }
    assert_eq!(preferment_progress(1.0, f64::NAN), 0.0);
}
