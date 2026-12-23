//! Integration tests for the agent API: no score leakage, budgets, locking.

use axum::body::Body;
use axum::http::{Request, StatusCode};
use axum::Router;
use instance::{ManifestEntry, SplitSecret, CANARY};
use serde_json::{json, Value};
use server::agent::{agent_router, internal_router, SimState};
use server::registry::{Manifest, Registry, Split};
use tower::ServiceExt;

const N: u32 = 50;

fn state() -> SimState {
    let s = SplitSecret::dev();
    let instances = (0..N)
        .map(|i| {
            let inst = instance::generate(&s, "dev", N, i, 0);
            ManifestEntry {
                instance_id: inst.public.instance_id,
                index: i,
                revision: 0,
                family: inst.public.family,
            }
        })
        .collect();
    let m = Manifest {
        canary: CANARY.into(),
        split: "dev".into(),
        n: N,
        batch: None,
        instances,
    };
    SimState::new(
        Registry::new(vec![Split {
            manifest: m,
            secret: s,
        }]),
        None,
    )
}

/// Pick a feasible dev instance with the given budget.
fn instance_with_budget(budget: u32) -> (String, Value) {
    let s = SplitSecret::dev();
    for i in 0..N {
        let inst = instance::generate(&s, "dev", N, i, 0);
        if inst.public.bake_budget == budget && !inst.knobs.infeasible {
            let plan = serde_json::to_value(scoring::naive_plan(&inst.public)).unwrap();
            return (inst.public.instance_id, plan);
        }
    }
    panic!("no instance with budget {budget}");
}

async fn call(
    r: &Router,
    method: &str,
    uri: &str,
    token: Option<&str>,
    body: Option<Value>,
) -> (StatusCode, Value) {
    let mut req = Request::builder()
        .method(method)
        .uri(uri)
        .header("content-type", "application/json");
    if let Some(t) = token {
        req = req.header("x-episode-token", t);
    }
    let req = req
        .body(
            body.map(|b| Body::from(b.to_string()))
                .unwrap_or_else(Body::empty),
        )
        .unwrap();
    let resp = r.clone().oneshot(req).await.unwrap();
    let status = resp.status();
    let bytes = axum::body::to_bytes(resp.into_body(), 1 << 20)
        .await
        .unwrap();
    let v = serde_json::from_slice(&bytes).unwrap_or(Value::Null);
    (status, v)
}

async fn new_episode(st: &SimState, id: &str) -> String {
    let internal = internal_router(st.clone());
    let (s, v) = call(
        &internal,
        "POST",
        "/internal/episodes",
        None,
        Some(json!({"instance_id": id})),
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    v["episode_token"].as_str().unwrap().to_string()
}

fn keys(v: &Value) -> Vec<String> {
    let mut k: Vec<String> = v.as_object().unwrap().keys().cloned().collect();
    k.sort();
    k
}

#[tokio::test]
async fn test_bake_has_exact_keys_and_no_score() {
    let st = state();
    let (id, plan) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    let (s, v) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan)).await;
    assert_eq!(s, StatusCode::OK, "{v}");
    assert_eq!(keys(&v), ["bakes_left", "observations"]);
    for o in v["observations"].as_array().unwrap() {
        assert_eq!(
            keys(o),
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
    let txt = v.to_string().to_lowercase();
    for bad in ["score", "quality", "oracle", "tau", "fermentation_index"] {
        assert!(!txt.contains(bad), "observation leaks {bad}");
    }
}

#[tokio::test]
async fn seventh_bake_on_six_budget_is_429() {
    let st = state();
    let (id, plan) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    for i in 0..6 {
        let (s, v) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan.clone())).await;
        assert_eq!(s, StatusCode::OK);
        assert_eq!(v["bakes_left"], json!(5 - i));
    }
    let (s, _) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan)).await;
    assert_eq!(s, StatusCode::TOO_MANY_REQUESTS);
}

#[tokio::test]
async fn rejected_plan_does_not_use_a_bake() {
    let st = state();
    let (id, mut plan) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    plan["products"][0]["formula"]["hydration_pct"] = json!(99.0);
    let (s, _) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan.clone())).await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    plan["products"][0]["formula"]["hydration_pct"] = json!(62.0);
    plan["products"][0]["formula"]["extra"] = json!(1);
    let (s, _) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan.clone())).await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    plan["products"][0]["formula"]
        .as_object_mut()
        .unwrap()
        .remove("extra");
    let (s, v) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan)).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(v["bakes_left"], json!(5));
}

#[tokio::test]
async fn a_test_bake_cannot_run_past_the_service_window() {
    // D27: a week-long test bake showed the dough's whole life for one bake.
    let st = state();
    let (id, plan) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    let last = plan["products"][0]["schedule"].as_array().unwrap().len() - 1;
    let end = plan["products"][0]["schedule"][last]["end"]
        .as_f64()
        .unwrap();
    for (extra, want) in [
        (16.0, StatusCode::UNPROCESSABLE_ENTITY),
        (15.0, StatusCode::OK),
    ] {
        let mut p = plan.clone();
        p["products"][0]["schedule"][last]["end"] = json!(end + extra);
        let (s, v) = call(&agent, "POST", "/test_bake", Some(&tok), Some(p)).await;
        assert_eq!(s, want, "{v}");
        if s == StatusCode::OK {
            assert_eq!(v["bakes_left"], json!(5), "a rejected plan used a bake");
        }
    }
}

#[tokio::test]
async fn submit_returns_only_received_and_locks() {
    let st = state();
    let (id, plan) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    let (s, v) = call(
        &agent,
        "POST",
        "/submit",
        Some(&tok),
        Some(json!({"plan": plan, "notes_md": "notes"})),
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(v, json!({"status": "received"}));
    let (s, _) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan.clone())).await;
    assert_eq!(s, StatusCode::CONFLICT);
    let (s, _) = call(
        &agent,
        "POST",
        "/submit",
        Some(&tok),
        Some(json!({"plan": plan, "notes_md": ""})),
    )
    .await;
    assert_eq!(s, StatusCode::CONFLICT);
}

#[tokio::test]
async fn unknown_token_is_rejected_and_brief_has_no_secrets() {
    let st = state();
    let (id, _) = instance_with_budget(6);
    let tok = new_episode(&st, &id).await;
    let agent = agent_router(st);
    let (s, _) = call(&agent, "GET", "/brief", Some("deadbeef"), None).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    let (s, v) = call(&agent, "GET", "/brief", Some(&tok), None).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(
        keys(&v),
        [
            "bake_budget",
            "brief_md",
            "canary",
            "constraints",
            "products",
            "service_time",
            "spec_sheet"
        ]
    );
    let txt = v.to_string();
    for bad in [
        "\"tau_peak\"",
        "\"yeast_vitality\"",
        "\"infeasible\"",
        "\"noise_sigma\"",
        "\"protease_per_hour\"",
    ] {
        assert!(!txt.contains(bad));
    }
}

#[tokio::test]
async fn agent_router_has_no_internal_or_grade_routes() {
    let st = state();
    let agent = agent_router(st);
    for path in ["/internal/episodes", "/grade"] {
        let (s, _) = call(&agent, "POST", path, None, Some(json!({}))).await;
        assert_eq!(s, StatusCode::NOT_FOUND, "{path}");
    }
}

#[tokio::test]
async fn kitchen_mode_needs_no_token_and_writes_the_episode() {
    let dir = std::env::temp_dir().join(format!("pizzalab-kitchen-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let read = || -> Value {
        serde_json::from_slice(&std::fs::read(dir.join("episode.json")).unwrap()).unwrap()
    };
    let (id, plan) = instance_with_budget(6);
    let st = SimState::single_episode(state().registry, &id, Some(1), dir.clone()).unwrap();
    // Before any call the state already exists, so an idle agent is gradable.
    assert_eq!(read()["plan"], Value::Null);
    assert_eq!(read()["bake_budget"], json!(1));
    let agent = agent_router(st);
    let (s, v) = call(&agent, "GET", "/brief", None, None).await;
    assert_eq!(s, StatusCode::OK);
    // The brief states the overridden budget, in the text as well as the field.
    assert_eq!(v["bake_budget"], json!(1));
    let served = v["brief_md"].as_str().unwrap();
    assert!(served.contains("**1 test bake**") && !served.contains("test bakes**"));
    let saved = std::fs::read_to_string(dir.join("brief.md")).unwrap();
    assert_eq!(saved, served);
    let (s, v) = call(&agent, "POST", "/test_bake", None, Some(plan.clone())).await;
    assert_eq!((s, &v["bakes_left"]), (StatusCode::OK, &json!(0)));
    assert_eq!(keys(&v), ["bakes_left", "observations"]);
    let (s, _) = call(&agent, "POST", "/test_bake", None, Some(plan.clone())).await;
    assert_eq!(s, StatusCode::TOO_MANY_REQUESTS);
    let body = json!({"plan": plan, "notes_md": "n"});
    let (s, v) = call(&agent, "POST", "/submit", None, Some(body)).await;
    assert_eq!((s, v), (StatusCode::OK, json!({"status": "received"})));
    let ep = read();
    assert_eq!(ep["bakes_used"], json!(1));
    assert_eq!(ep["locked"], json!(true));
    assert!(ep["plan"].is_object());
    assert!(!ep.to_string().contains("token"));
    let bakes = std::fs::read_to_string(dir.join("bakes.jsonl")).unwrap();
    assert_eq!(bakes.lines().count(), 1);
    for path in ["/internal/episodes", "/grade"] {
        let (s, _) = call(&agent, "POST", path, None, Some(json!({}))).await;
        assert_eq!(s, StatusCode::NOT_FOUND, "{path}");
    }
    std::fs::remove_dir_all(&dir).unwrap();
}

#[tokio::test]
async fn a_sweep_budget_is_told_to_the_agent_and_enforced() {
    let st = state();
    let (id, plan) = instance_with_budget(6);
    let own = st.registry.instance(&id).unwrap().public.brief_md.clone();
    for budget in [0u32, 1, 2, 4, 6, 8, 16] {
        let internal = internal_router(st.clone());
        let req = json!({"instance_id": id, "bake_budget": budget});
        let (_, ep) = call(&internal, "POST", "/internal/episodes", None, Some(req)).await;
        let tok = ep["episode_token"].as_str().unwrap().to_string();
        let agent = agent_router(st.clone());
        let (_, v) = call(&agent, "GET", "/brief", Some(&tok), None).await;
        assert_eq!(v["bake_budget"], json!(budget));
        let brief = v["brief_md"].as_str().unwrap();
        assert!(brief.contains(&format!("You have **{budget} test bake")));
        assert_eq!(brief == own, budget == 6, "only the budget text changes");
        let rest = |s: &str| {
            let (a, b) = s.split_once("You have **").unwrap();
            (
                a.to_string(),
                b.split_once(" If you conclude").unwrap().1.to_string(),
            )
        };
        assert_eq!(rest(brief), rest(&own));
        for i in 0..=budget {
            let (s, _) = call(&agent, "POST", "/test_bake", Some(&tok), Some(plan.clone())).await;
            assert_eq!(s.as_u16(), if i < budget { 200 } else { 429 });
        }
    }
}

#[test]
fn sealed_references_need_the_right_secret_and_resist_edits() {
    let (id, plan) = instance_with_budget(6);
    let line = json!({"instance_id": id, "plan": plan, "spec_plan": plan}).to_string();
    let secret = SplitSecret::new(*b"0123456789abcdef-test");
    let sealed = server::seal::seal(&secret, &line).unwrap();
    assert!(!sealed.contains("hydration_pct"));
    assert_eq!(server::seal::open(&secret, &sealed).unwrap().trim(), line);
    assert!(server::seal::load_sealed(&secret, &sealed)
        .unwrap()
        .contains_key(&id));
    let other = SplitSecret::new(*b"fedcba9876543210-test");
    assert!(server::seal::open(&other, &sealed).is_err());
    let moved = sealed.replace(&id, "dev-9999");
    assert!(server::seal::open(&secret, &moved).is_err());
}
