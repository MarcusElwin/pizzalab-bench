//! Grade API (port 9090, on net-grade only). Holds the oracle plans and split
//! secrets. Parses submissions as JSON against the strict schema; never
//! executes agent output.

use crate::registry::Registry;
use anyhow::{Context, Result};
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use scoring::plan::Plan;
use scoring::{Anchors, Grade};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OracleEntry {
    pub instance_id: String,
    pub plan: Plan,
    #[serde(default)]
    pub q_oracle: Option<f64>,
    #[serde(default)]
    pub q_baseline: Option<f64>,
    /// The spec-sheet reference plan (D14).
    #[serde(default)]
    pub spec_plan: Option<Plan>,
}

/// Reference plans for one instance: the oracle (100) and the spec-sheet plan.
#[derive(Debug, Clone)]
pub struct References {
    pub oracle: Plan,
    pub spec: Option<Plan>,
}

pub fn load_oracles(path: &Path) -> Result<HashMap<String, References>> {
    let txt = std::fs::read_to_string(path)
        .with_context(|| format!("reading oracle file {}", path.display()))?;
    parse_oracles(&txt)
}

pub fn parse_oracles(txt: &str) -> Result<HashMap<String, References>> {
    let mut out = HashMap::new();
    for (i, line) in txt.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let e: OracleEntry =
            serde_json::from_str(line).with_context(|| format!("oracle line {}", i + 1))?;
        out.insert(
            e.instance_id,
            References {
                oracle: e.plan,
                spec: e.spec_plan,
            },
        );
    }
    Ok(out)
}

#[derive(Clone)]
pub struct GraderState {
    pub registry: Registry,
    pub oracles: Arc<HashMap<String, References>>,
    pub sim_internal: String,
    pub client: reqwest::Client,
    anchors: Arc<Mutex<HashMap<String, Anchors>>>,
}

impl GraderState {
    pub fn new(
        registry: Registry,
        oracles: HashMap<String, References>,
        sim_internal: String,
    ) -> Self {
        Self {
            registry,
            oracles: Arc::new(oracles),
            sim_internal,
            client: reqwest::Client::new(),
            anchors: Default::default(),
        }
    }

    /// Re-parse a plan against the strict schema: the grader trusts nothing it
    /// is handed. An invalid plan counts as no submission.
    pub fn recheck(&self, instance_id: &str, plan: Option<Value>) -> Option<Plan> {
        let plan = scoring::plan::parse(&plan?).ok()?;
        let inst = self.registry.instance(instance_id)?;
        scoring::plan::validate(&plan, &inst.public).ok()?;
        Some(plan)
    }

    /// Grade a submission for an instance.
    pub fn grade(
        &self,
        instance_id: &str,
        plan: Option<&Plan>,
        bakes_used: u32,
    ) -> Result<Grade, String> {
        let inst = self
            .registry
            .instance(instance_id)
            .ok_or("unknown instance")?;
        let secret = self
            .registry
            .secret(instance_id)
            .ok_or("no secret for split")?;
        let refs = self
            .oracles
            .get(instance_id)
            .ok_or("no oracle plan for instance")?;
        // Every graded instance reports its spec-sheet reference line (D14).
        let spec = refs
            .spec
            .as_ref()
            .ok_or("no spec-sheet reference plan for instance")?;
        let seeds = instance::grading_seeds(secret, instance_id);
        let a = {
            let cached = self.anchors.lock().unwrap().get(instance_id).copied();
            match cached {
                Some(a) => a,
                None => {
                    let a = scoring::anchors_with_spec(&inst, &refs.oracle, spec, &seeds);
                    self.anchors
                        .lock()
                        .unwrap()
                        .insert(instance_id.to_string(), a);
                    a
                }
            }
        };
        Ok(scoring::grade(plan, &inst, &seeds, &a, bakes_used))
    }
}

pub fn grade_router(state: GraderState) -> Router {
    Router::new()
        .route("/grade", post(grade))
        .route("/healthz", get(|| async { "ok" }))
        .with_state(state)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GradeReq {
    episode_token: String,
}

#[derive(Deserialize)]
struct EpisodeView {
    instance_id: String,
    bakes_used: u32,
    plan: Option<Value>,
}

async fn grade(State(st): State<GraderState>, Json(req): Json<GradeReq>) -> Response {
    if !req.episode_token.chars().all(|c| c.is_ascii_hexdigit()) {
        return (
            StatusCode::UNPROCESSABLE_ENTITY,
            Json(json!({"error": "bad token"})),
        )
            .into_response();
    }
    let url = format!(
        "{}/internal/episodes/{}",
        st.sim_internal.trim_end_matches('/'),
        req.episode_token
    );
    let ep: EpisodeView = match st.client.get(&url).send().await {
        Ok(r) if r.status().is_success() => match r.json().await {
            Ok(v) => v,
            Err(e) => {
                return (
                    StatusCode::BAD_GATEWAY,
                    Json(json!({"error": format!("bad episode payload: {e}")})),
                )
                    .into_response()
            }
        },
        Ok(r) => {
            return (
                StatusCode::NOT_FOUND,
                Json(json!({"error": format!("episode lookup: {}", r.status())})),
            )
                .into_response()
        }
        Err(e) => {
            return (
                StatusCode::BAD_GATEWAY,
                Json(json!({"error": format!("sim unreachable: {e}")})),
            )
                .into_response()
        }
    };
    let plan = st.recheck(&ep.instance_id, ep.plan);
    let inst_id = ep.instance_id.clone();
    let bakes = ep.bakes_used;
    let res = tokio::task::spawn_blocking(move || st.grade(&inst_id, plan.as_ref(), bakes)).await;
    match res {
        Ok(Ok(g)) => Json(g).into_response(),
        Ok(Err(e)) => (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"error": e}))).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}
