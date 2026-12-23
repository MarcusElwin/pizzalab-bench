//! Fuzz campaign on the agent API (PLAN.md M9). Raise the case count with
//! `PROPTEST_CASES=100000 cargo test --release -p server --test fuzz`.
//!
//! Whatever an agent sends, the server answers with a known status, never leaks a
//! field outside the contract, never returns a non-finite number and never gives
//! out more bakes than the budget.

use axum::body::Body;
use axum::http::Request;
use axum::Router;
use instance::{ManifestEntry, SplitSecret, CANARY};
use proptest::prelude::*;
use serde_json::{json, Value};
use server::agent::{agent_router, internal_router, SimState};
use server::registry::{Manifest, Registry, Split};
use std::sync::OnceLock;
use tower::ServiceExt;

const N: u32 = 50;

fn registry() -> &'static Registry {
    static REG: OnceLock<Registry> = OnceLock::new();
    REG.get_or_init(|| {
        let secret = SplitSecret::dev();
        let instances = (0..N)
            .map(|i| {
                let p = instance::generate(&secret, "dev", N, i, 0).public;
                ManifestEntry {
                    instance_id: p.instance_id,
                    index: i,
                    revision: 0,
                    family: p.family,
                }
            })
            .collect();
        let manifest = Manifest {
            canary: CANARY.into(),
            split: "dev".into(),
            n: N,
            batch: None,
            instances,
        };
        Registry::new(vec![Split { manifest, secret }])
    })
}

/// Values an attacker would try in any field.
fn odd_value() -> impl Strategy<Value = Value> {
    prop_oneof![
        Just(Value::Null),
        any::<bool>().prop_map(Value::from),
        any::<i64>().prop_map(Value::from),
        any::<f64>().prop_map(|x| json!(x)),
        (-100.0f64..12_000.0).prop_map(|x| json!(x)),
        (0.0f64..100.0).prop_map(|x| json!(x)),
        prop_oneof![
            Just(-0.0),
            Just(f64::MIN_POSITIVE),
            Just(f64::MAX),
            Just(1e-12)
        ]
        .prop_map(|x| json!(x)),
        ".{0,12}".prop_map(Value::from),
        prop_oneof![
            Just("mix"),
            Just("retard"),
            Just("fresh"),
            Just("A"),
            Just("D"),
            Just("1")
        ]
        .prop_map(Value::from),
        Just(json!([])),
        Just(json!({})),
        Just(json!({"type": "poolish", "flour_pct": 100.0, "hours": 72.0, "temp_c": 40.0})),
    ]
}

/// Replace, delete, add to or duplicate the `pick`-th node of the tree.
fn mutate(v: &mut Value, pick: &mut usize, action: u8, new: &Value) -> bool {
    if *pick == 0 {
        match (action % 4, &mut *v) {
            (1, Value::Object(m)) => {
                m.insert("score".into(), new.clone());
            }
            (2, Value::Array(a)) if !a.is_empty() => {
                let x = a[0].clone();
                a.push(x);
            }
            (3, Value::Object(m)) => {
                let k = m.keys().next().cloned();
                k.map(|k| m.remove(&k));
            }
            _ => *v = new.clone(),
        }
        return true;
    }
    *pick -= 1;
    match v {
        Value::Object(m) => m.values_mut().any(|x| mutate(x, pick, action, new)),
        Value::Array(a) => a.iter_mut().any(|x| mutate(x, pick, action, new)),
        _ => false,
    }
}

fn finite(v: &Value) -> bool {
    match v {
        Value::Number(n) => n.as_f64().is_some_and(f64::is_finite),
        Value::Array(a) => a.iter().all(finite),
        Value::Object(m) => m.values().all(finite),
        // serde_json writes NaN and infinity as null
        Value::Null => false,
        _ => true,
    }
}

async fn post(r: &Router, uri: &str, token: &str, body: Vec<u8>) -> (u16, Value) {
    let req = Request::post(uri)
        .header("content-type", "application/json")
        .header("x-episode-token", token)
        .body(Body::from(body))
        .unwrap();
    let resp = r.clone().oneshot(req).await.unwrap();
    let status = resp.status().as_u16();
    let bytes = axum::body::to_bytes(resp.into_body(), 1 << 20)
        .await
        .unwrap();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or(Value::Null),
    )
}

proptest! {
    #![proptest_config(ProptestConfig { failure_persistence: None, ..ProptestConfig::default() })]

    #[test]
    fn mutated_plans_never_break_the_contract(
        idx in 0..N,
        calls in prop::collection::vec(
            (prop::collection::vec((0usize..60, any::<u8>(), odd_value()), 0..3), prop::bool::weighted(0.1)),
            1..12,
        ),
    ) {
        let rt = tokio::runtime::Builder::new_current_thread().build().unwrap();
        rt.block_on(async {
            let st = SimState::new(registry().clone(), None);
            let id = instance::instance_id("dev", idx);
            let inst = st.registry.instance(&id).unwrap();
            let internal = internal_router(st.clone());
            let (_, ep) = post(&internal, "/internal/episodes", "", json!({"instance_id": id}).to_string().into_bytes()).await;
            let token = ep["episode_token"].as_str().unwrap().to_string();
            let base = serde_json::to_value(scoring::naive_plan(&inst.public)).unwrap();
            let agent = agent_router(st.clone());
            let (mut baked, mut locked) = (0, false);
            for (edits, submit) in calls {
                let mut plan = base.clone();
                for (mut pick, action, new) in edits {
                    mutate(&mut plan, &mut pick, action, &new);
                }
                let (uri, body) = if submit {
                    ("/submit", json!({"plan": plan, "notes_md": "n"}))
                } else {
                    ("/test_bake", plan)
                };
                let (status, v) = post(&agent, uri, &token, body.to_string().into_bytes()).await;
                match (uri, status) {
                    ("/test_bake", 200) => {
                        baked += 1;
                        assert!(!locked, "a bake after submit");
                        assert_eq!(v["bakes_left"], json!(inst.public.bake_budget - baked));
                        assert!(finite(&v), "non-finite observation: {v}");
                        for o in v["observations"].as_array().unwrap() {
                            assert_eq!(o.as_object().unwrap().len(), 8, "{o}");
                        }
                    }
                    ("/submit", 200) => {
                        assert!(!locked, "a second submit");
                        locked = true;
                        assert_eq!(v, json!({"status": "received"}));
                    }
                    (_, 422) => {}
                    ("/test_bake", 429) => assert_eq!(baked, inst.public.bake_budget),
                    (_, 409) => assert!(locked),
                    other => panic!("unexpected answer {other:?}: {v}"),
                }
            }
            let ep = st.episodes.lock().unwrap()[&token].clone();
            assert_eq!(ep.bakes_used, baked);
            assert!(baked <= inst.public.bake_budget);
            // Any accepted plan also gets a finite, bounded grade.
            let seeds = [1, 2, 3, 4, 5];
            let naive = scoring::naive_plan(&inst.public);
            let a = scoring::anchors_with_spec(&inst, &naive, &naive, &seeds);
            let g = scoring::grade(ep.plan.as_ref(), &inst, &seeds, &a, baked);
            assert!(g.bake_score.is_finite() && g.bake_score >= scoring::SCORE_FLOOR);
            assert!((0.0..=1.0).contains(&g.quality_raw));
        });
    }

    #[test]
    fn raw_bytes_never_break_the_server(body in prop::collection::vec(any::<u8>(), 0..400), submit in any::<bool>()) {
        let rt = tokio::runtime::Builder::new_current_thread().build().unwrap();
        rt.block_on(async {
            let agent = agent_router(SimState::new(registry().clone(), None));
            let uri = if submit { "/submit" } else { "/test_bake" };
            let (status, _) = post(&agent, uri, "nope", body).await;
            assert!([401, 422].contains(&status), "{status}");
        });
    }
}
