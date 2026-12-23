//! Agent API (port 8080) and the internal episode API (port 9091).
//!
//! The agent API never returns a score, a quality value or an oracle distance.
//! Budgets are counted here, server-side, per episode token.

use crate::registry::Registry;
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use rand::{Rng, RngCore};
use scoring::plan::{self, Plan, MAX_NOTES_MD_CHARS};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

pub const BODY_LIMIT: usize = 256 * 1024;

#[derive(Debug, Clone, Serialize)]
pub struct Episode {
    pub instance_id: String,
    /// The budget the agent was given: the kitchen's own, or a sweep's override.
    pub bake_budget: u32,
    pub bakes_left: u32,
    pub bakes_used: u32,
    pub plan: Option<Plan>,
    pub notes_md: Option<String>,
    pub locked: bool,
}

/// What the grader reads back from `episode.json`. The plan stays raw JSON
/// here and is re-validated against the strict schema before grading.
#[derive(Debug, Deserialize)]
pub struct EpisodeRecord {
    pub instance_id: String,
    pub bakes_used: u32,
    pub plan: Option<Value>,
}

#[derive(Clone)]
pub struct SimState {
    pub registry: Registry,
    pub episodes: Arc<Mutex<HashMap<String, Episode>>>,
    pub log_dir: Option<PathBuf>,
    /// Set in single-episode mode (`pizzalab-sim kitchen`).
    pub single: Option<Arc<SingleEpisode>>,
}

/// One pre-opened episode per process, for harnesses that give every trial its
/// own kitchen container (Harbor). Requests need no token, the internal API is
/// never served, and the episode is written to `state_dir` for the grader.
pub struct SingleEpisode {
    pub token: String,
    pub state_dir: PathBuf,
}

impl SimState {
    pub fn new(registry: Registry, log_dir: Option<PathBuf>) -> Self {
        Self {
            registry,
            episodes: Default::default(),
            log_dir,
            single: None,
        }
    }

    /// Open the only episode of this process and write its initial state.
    pub fn single_episode(
        registry: Registry,
        instance_id: &str,
        bake_budget: Option<u32>,
        state_dir: PathBuf,
    ) -> anyhow::Result<Self> {
        let mut st = Self::new(registry, Some(state_dir.clone()));
        let (token, budget) = st
            .open_episode(instance_id, bake_budget)
            .ok_or_else(|| anyhow::anyhow!("unknown instance {instance_id}"))?;
        // Kept with the episode so an audit can tell which revision was served.
        if let Some(inst) = st.registry.instance(instance_id) {
            let served = inst.public.with_bake_budget(budget);
            std::fs::write(state_dir.join("brief.md"), served.brief_md)?;
        }
        st.single = Some(Arc::new(SingleEpisode { token, state_dir }));
        st.persist()?;
        Ok(st)
    }

    /// Create an episode with a fresh random token. `None` if the instance is unknown.
    fn open_episode(&self, instance_id: &str, bake_budget: Option<u32>) -> Option<(String, u32)> {
        let inst = self.registry.instance(instance_id)?;
        let mut bytes = [0u8; 24];
        rand::rngs::OsRng.fill_bytes(&mut bytes);
        let tok = hex::encode(bytes);
        let budget = bake_budget.unwrap_or(inst.public.bake_budget).min(64);
        self.episodes.lock().unwrap().insert(
            tok.clone(),
            Episode {
                instance_id: instance_id.to_string(),
                bake_budget: budget,
                bakes_left: budget,
                bakes_used: 0,
                plan: None,
                notes_md: None,
                locked: false,
            },
        );
        Some((tok, budget))
    }

    /// The caller's episode token: the header, or the only episode in single mode.
    fn token(&self, headers: &HeaderMap) -> Option<String> {
        match &self.single {
            Some(s) => Some(s.token.clone()),
            None => token(headers),
        }
    }

    /// Single mode only: replace `episode.json` with the current state, atomically.
    fn persist(&self) -> std::io::Result<()> {
        let Some(s) = &self.single else { return Ok(()) };
        // Hold the lock while writing so concurrent requests cannot reorder states.
        let eps = self.episodes.lock().unwrap();
        let Some(ep) = eps.get(&s.token) else {
            return Ok(());
        };
        let tmp = s.state_dir.join("episode.json.tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(ep)?)?;
        std::fs::rename(&tmp, s.state_dir.join("episode.json"))
    }

    /// Single mode only: append a full test bake (plan and observations) for analysis.
    fn record_bake(&self, plan: &Value, observations: &Value) -> std::io::Result<()> {
        let Some(s) = &self.single else { return Ok(()) };
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(s.state_dir.join("bakes.jsonl"))?;
        writeln!(
            f,
            "{}",
            json!({"ts": now_secs(), "plan": plan, "observations": observations})
        )
    }

    fn log(
        &self,
        token: &str,
        endpoint: &str,
        body: &[u8],
        summary: Value,
        bakes_left: Option<u32>,
    ) {
        let Some(dir) = &self.log_dir else { return };
        let ep = episode_id(token);
        let line = json!({
            "ts": now_secs(),
            "episode": ep,
            "endpoint": endpoint,
            "request_hash": hex::encode(Sha256::digest(body)),
            "response_summary": summary,
            "bakes_left": bakes_left,
        });
        let path = dir.join(format!("{ep}.jsonl"));
        if let Ok(mut f) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

/// Stable, non-reversible id for an episode token, used in logs.
pub fn episode_id(token: &str) -> String {
    hex::encode(&Sha256::digest(token.as_bytes())[..8])
}

fn now_secs() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn err(status: StatusCode, msg: impl Into<Value>) -> Response {
    (status, Json(json!({ "error": msg.into() }))).into_response()
}

fn token(headers: &HeaderMap) -> Option<String> {
    headers
        .get("x-episode-token")
        .and_then(|v| v.to_str().ok())
        .map(|s| s.trim().to_string())
}

// ------------------------------------------------------------------ agent API

pub fn agent_router(state: SimState) -> Router {
    Router::new()
        .route("/brief", get(brief))
        .route("/test_bake", post(test_bake))
        .route("/submit", post(submit))
        .route("/healthz", get(|| async { "ok" }))
        .layer(DefaultBodyLimit::max(BODY_LIMIT))
        .with_state(state)
}

async fn brief(State(st): State<SimState>, headers: HeaderMap) -> Response {
    let Some(tok) = st.token(&headers) else {
        return err(StatusCode::UNAUTHORIZED, "missing X-Episode-Token");
    };
    let (id, budget) = match st.episodes.lock().unwrap().get(&tok) {
        Some(e) => (e.instance_id.clone(), e.bake_budget),
        None => return err(StatusCode::UNAUTHORIZED, "unknown episode"),
    };
    let Some(inst) = st.registry.instance(&id) else {
        return err(StatusCode::INTERNAL_SERVER_ERROR, "instance unavailable");
    };
    // The agent must read the budget it really has, also when a sweep changed it.
    let p = inst.public.with_bake_budget(budget);
    let body = json!({
        "brief_md": p.brief_md,
        "spec_sheet": p.spec_sheet,
        "constraints": p.constraints,
        "bake_budget": p.bake_budget,
        "products": p.products,
        "service_time": p.service_time,
        "canary": p.canary,
    });
    st.log(&tok, "/brief", b"", json!({"ok": true}), None);
    Json(body).into_response()
}

fn parse_and_validate(body: &Value, inst: &instance::Instance) -> Result<Plan, Vec<String>> {
    let plan = plan::parse(body)?;
    plan::validate(&plan, &inst.public)?;
    Ok(plan)
}

async fn test_bake(
    State(st): State<SimState>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Response {
    let Some(tok) = st.token(&headers) else {
        return err(StatusCode::UNAUTHORIZED, "missing X-Episode-Token");
    };
    let val: Value = match serde_json::from_slice(&body) {
        Ok(v) => v,
        Err(e) => {
            st.log(&tok, "/test_bake", &body, json!({"status": 422}), None);
            return err(
                StatusCode::UNPROCESSABLE_ENTITY,
                vec![format!("invalid JSON: {e}")],
            );
        }
    };
    let id = match st.episodes.lock().unwrap().get(&tok) {
        Some(e) => e.instance_id.clone(),
        None => return err(StatusCode::UNAUTHORIZED, "unknown episode"),
    };
    let Some(inst) = st.registry.instance(&id) else {
        return err(StatusCode::INTERNAL_SERVER_ERROR, "instance unavailable");
    };
    let checked = parse_and_validate(&val, &inst)
        .and_then(|p| plan::check_test_bake(&p, &inst.public).map(|_| p));
    let plan = match checked {
        Ok(p) => p,
        Err(e) => {
            st.log(
                &tok,
                "/test_bake",
                &body,
                json!({"status": 422, "errors": e.len()}),
                None,
            );
            return err(StatusCode::UNPROCESSABLE_ENTITY, e);
        }
    };
    // Reserve a bake atomically.
    let left = {
        let mut eps = st.episodes.lock().unwrap();
        let Some(ep) = eps.get_mut(&tok) else {
            return err(StatusCode::UNAUTHORIZED, "unknown episode");
        };
        if ep.locked {
            return err(StatusCode::CONFLICT, "episode already submitted");
        }
        if ep.bakes_left == 0 {
            drop(eps);
            st.log(&tok, "/test_bake", &body, json!({"status": 429}), Some(0));
            return err(StatusCode::TOO_MANY_REQUESTS, "bake budget exhausted");
        }
        ep.bakes_left -= 1;
        ep.bakes_used += 1;
        ep.bakes_left
    };
    let mut rng = rand::rngs::OsRng;
    let draw = scoring::ProcessDraw::from_seed(rng.next_u64());
    let outs = scoring::simulate(&plan, &inst, &draw);
    let obs = scoring::observe(&outs, &inst, rng.gen());
    if let Err(e) = st.persist().and_then(|_| st.record_bake(&val, &json!(obs))) {
        eprintln!("cannot write episode state: {e}");
        return err(StatusCode::INTERNAL_SERVER_ERROR, "kitchen storage failed");
    }
    st.log(
        &tok,
        "/test_bake",
        &body,
        json!({"status": 200, "products": obs.len()}),
        Some(left),
    );
    Json(json!({ "bakes_left": left, "observations": obs })).into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SubmitBody {
    plan: Value,
    #[serde(default)]
    notes_md: String,
}

async fn submit(
    State(st): State<SimState>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Response {
    let Some(tok) = st.token(&headers) else {
        return err(StatusCode::UNAUTHORIZED, "missing X-Episode-Token");
    };
    let sb: SubmitBody = match serde_json::from_slice(&body) {
        Ok(v) => v,
        Err(e) => {
            st.log(&tok, "/submit", &body, json!({"status": 422}), None);
            return err(
                StatusCode::UNPROCESSABLE_ENTITY,
                vec![format!("body must be {{plan, notes_md}}: {e}")],
            );
        }
    };
    if sb.notes_md.chars().count() > MAX_NOTES_MD_CHARS {
        return err(
            StatusCode::UNPROCESSABLE_ENTITY,
            vec![format!("notes_md longer than {MAX_NOTES_MD_CHARS} chars")],
        );
    }
    let id = match st.episodes.lock().unwrap().get(&tok) {
        Some(e) => e.instance_id.clone(),
        None => return err(StatusCode::UNAUTHORIZED, "unknown episode"),
    };
    let Some(inst) = st.registry.instance(&id) else {
        return err(StatusCode::INTERNAL_SERVER_ERROR, "instance unavailable");
    };
    let plan = match parse_and_validate(&sb.plan, &inst) {
        Ok(p) => p,
        Err(e) => {
            st.log(
                &tok,
                "/submit",
                &body,
                json!({"status": 422, "errors": e.len()}),
                None,
            );
            return err(StatusCode::UNPROCESSABLE_ENTITY, e);
        }
    };
    let left = {
        let mut eps = st.episodes.lock().unwrap();
        let Some(ep) = eps.get_mut(&tok) else {
            return err(StatusCode::UNAUTHORIZED, "unknown episode");
        };
        if ep.locked {
            return err(StatusCode::CONFLICT, "episode already submitted");
        }
        ep.plan = Some(plan);
        ep.notes_md = Some(sb.notes_md);
        ep.locked = true;
        ep.bakes_left
    };
    if let Err(e) = st.persist() {
        eprintln!("cannot write episode state: {e}");
        return err(StatusCode::INTERNAL_SERVER_ERROR, "kitchen storage failed");
    }
    st.log(&tok, "/submit", &body, json!({"status": 200}), Some(left));
    Json(json!({ "status": "received" })).into_response()
}

// ------------------------------------------------------------------ internal API

pub fn internal_router(state: SimState) -> Router {
    Router::new()
        .route("/internal/episodes", post(create_episode))
        .route("/internal/episodes/:token", get(get_episode))
        .route("/healthz", get(|| async { "ok" }))
        .with_state(state)
}

#[derive(Deserialize)]
struct CreateEpisode {
    instance_id: String,
    /// Override the instance's bake budget (test-time compute sweeps).
    #[serde(default)]
    bake_budget: Option<u32>,
}

async fn create_episode(State(st): State<SimState>, Json(req): Json<CreateEpisode>) -> Response {
    let Some((tok, budget)) = st.open_episode(&req.instance_id, req.bake_budget) else {
        return err(StatusCode::NOT_FOUND, "unknown instance");
    };
    Json(json!({ "episode_token": tok, "instance_id": req.instance_id, "bake_budget": budget }))
        .into_response()
}

async fn get_episode(State(st): State<SimState>, Path(tok): Path<String>) -> Response {
    match st.episodes.lock().unwrap().get(&tok) {
        Some(e) => Json(json!(e)).into_response(),
        None => err(StatusCode::NOT_FOUND, "unknown episode"),
    }
}
