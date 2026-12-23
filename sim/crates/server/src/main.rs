//! `pizzalab-sim` command line.

use anyhow::{Context, Result};
use clap::{Parser, Subcommand};
use instance::{ManifestEntry, SplitSecret, CANARY};
use server::agent::{agent_router, internal_router, SimState};
use server::grader::{grade_router, load_oracles, GraderState, References};
use server::registry::{Manifest, Registry};
use std::collections::HashMap;
use std::io::{BufRead, Write};
use std::path::PathBuf;

#[derive(Parser)]
#[command(
    name = "pizzalab-sim",
    version,
    about = "Pizza Lab simulator, agent API and grader"
)]
struct Cli {
    #[command(subcommand)]
    cmd: Cmd,
}

#[derive(Subcommand)]
enum Cmd {
    /// Generate a split manifest (and public task files).
    Gen {
        #[arg(long)]
        split: String,
        #[arg(long)]
        n: u32,
        /// Stratify in batches of this size, so that a split can grow without
        /// changing its earlier instances (default: one batch of n).
        #[arg(long)]
        batch: Option<u32>,
        /// Secret file. Optional only for the public dev split.
        #[arg(long)]
        secret_file: Option<PathBuf>,
        #[arg(long)]
        out: PathBuf,
        /// Comma-separated instance ids to regenerate with a new revision.
        #[arg(long, default_value = "")]
        bump: String,
        /// Write only the manifest of ids (for the private hold-out).
        #[arg(long)]
        ids_only: bool,
    },
    /// JSON-lines evaluation server on stdin/stdout (oracle search, private).
    Eval {
        #[arg(long = "split", required = true)]
        splits: Vec<String>,
    },
    /// Run the agent API and the internal episode API.
    Serve {
        #[arg(long = "split", required = true)]
        splits: Vec<String>,
        #[arg(long, default_value = "0.0.0.0:8080")]
        agent_addr: String,
        /// Comma-separated listen addresses for the internal API. Bind it to the
        /// grade and host networks only, never to the agent network.
        #[arg(long, default_value = "127.0.0.1:9091")]
        internal_addr: String,
        #[arg(long)]
        log_dir: Option<PathBuf>,
    },
    /// Run the grade API.
    Grader {
        #[arg(long = "split", required = true)]
        splits: Vec<String>,
        #[arg(long = "oracle", required = true)]
        oracles: Vec<PathBuf>,
        #[arg(long, default_value = "0.0.0.0:9090")]
        addr: String,
        #[arg(long, default_value = "http://sim:9091")]
        sim_internal: String,
    },
    /// Agent API for one pre-opened episode, without tokens or internal API.
    /// Used as the per-trial kitchen container of the Harbor tasks.
    Kitchen {
        #[arg(long)]
        split: String,
        #[arg(long)]
        instance: String,
        #[arg(long, default_value = "0.0.0.0:8080")]
        addr: String,
        /// Where episode.json, bakes.jsonl and the access log are written.
        #[arg(long)]
        state_dir: PathBuf,
        /// Override the instance's bake budget (empty = keep it).
        #[arg(long, default_value = "")]
        bake_budget: String,
    },
    /// Grade one episode.json written by `kitchen` and print the grade as JSON.
    GradeEpisode {
        #[arg(long)]
        split: String,
        /// Plain oracle.jsonl, or a sealed file (`*.sealed.jsonl`).
        #[arg(long)]
        oracle: PathBuf,
        #[arg(long)]
        episode: PathBuf,
        /// Refuse an episode that belongs to another instance.
        #[arg(long)]
        instance: String,
    },
    /// Encrypt an oracle.jsonl with the split secret (or decrypt with --open).
    Seal {
        #[arg(long)]
        secret_file: PathBuf,
        #[arg(long)]
        input: PathBuf,
        #[arg(long)]
        out: PathBuf,
        #[arg(long)]
        open: bool,
    },
    /// Everything in one process on localhost, for development.
    Local {
        #[arg(long = "split", required = true)]
        splits: Vec<String>,
        #[arg(long = "oracle")]
        oracles: Vec<PathBuf>,
        #[arg(long, default_value = "127.0.0.1:8080")]
        agent_addr: String,
        #[arg(long, default_value = "127.0.0.1:9091")]
        internal_addr: String,
        #[arg(long, default_value = "127.0.0.1:9090")]
        grade_addr: String,
        #[arg(long)]
        log_dir: Option<PathBuf>,
    },
}

fn registry(specs: &[String]) -> Result<Registry> {
    let splits = specs
        .iter()
        .map(|s| Registry::parse_spec(s))
        .collect::<Result<Vec<_>>>()?;
    Ok(Registry::new(splits))
}

fn oracles(paths: &[PathBuf]) -> Result<HashMap<String, References>> {
    let mut all = HashMap::new();
    for p in paths {
        all.extend(load_oracles(p)?);
    }
    Ok(all)
}

async fn serve(router: axum::Router, addr: &str) -> Result<()> {
    let listener = tokio::net::TcpListener::bind(addr)
        .await
        .with_context(|| format!("binding {addr}"))?;
    eprintln!("listening on {addr}");
    axum::serve(listener, router).await?;
    Ok(())
}

fn gen(
    split: &str,
    n: u32,
    batch: Option<u32>,
    secret_file: Option<PathBuf>,
    out: PathBuf,
    bump: &str,
    ids_only: bool,
) -> Result<()> {
    let secret = match secret_file {
        Some(p) => SplitSecret::from_file(&p)?,
        None if split == "dev" => SplitSecret::dev(),
        None => anyhow::bail!("--secret-file is required for split {split}"),
    };
    if batch == Some(0) {
        anyhow::bail!("--batch must be at least 1");
    }
    std::fs::create_dir_all(&out)?;
    let manifest_path = out.join("manifest.json");
    let old = Manifest::load(&manifest_path).ok();
    // Keep the batch size of an existing manifest: another one would change every instance.
    let batch = batch.or(old.as_ref().and_then(|m| m.batch));
    let old: HashMap<String, u32> = old
        .map(|m| {
            m.instances
                .into_iter()
                .map(|e| (e.instance_id, e.revision))
                .collect()
        })
        .unwrap_or_default();
    let bumps: Vec<&str> = bump
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    let mut entries = Vec::new();
    if !ids_only {
        std::fs::create_dir_all(out.join("tasks"))?;
    }
    for i in 0..n {
        let id = instance::instance_id(split, i);
        let mut rev = old.get(&id).copied().unwrap_or(0);
        if bumps.contains(&id.as_str()) {
            rev += 1;
        }
        let inst = instance::generate(&secret, split, batch.unwrap_or(n), i, rev);
        if !ids_only {
            let js = serde_json::to_string_pretty(&inst.public)?;
            std::fs::write(out.join("tasks").join(format!("{id}.json")), js + "\n")?;
        }
        entries.push(ManifestEntry {
            instance_id: id,
            index: i,
            revision: rev,
            family: inst.public.family,
        });
    }
    let m = Manifest {
        canary: CANARY.into(),
        split: split.into(),
        n,
        batch,
        instances: entries,
    };
    std::fs::write(&manifest_path, serde_json::to_string_pretty(&m)? + "\n")?;
    eprintln!("wrote {} instances to {}", n, out.display());
    Ok(())
}

/// One request per line. Ops: eval, anchors, naive, public.
fn eval_loop(reg: Registry) -> Result<()> {
    let stdin = std::io::stdin();
    let mut stdout = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let resp = match handle_eval(&reg, &line) {
            Ok(v) => v,
            Err(e) => serde_json::json!({"error": e.to_string()}),
        };
        writeln!(stdout, "{resp}")?;
        stdout.flush()?;
    }
    Ok(())
}

fn handle_eval(reg: &Registry, line: &str) -> Result<serde_json::Value> {
    use serde_json::json;
    let req: serde_json::Value = serde_json::from_str(line)?;
    let id = req["instance_id"].as_str().context("instance_id")?;
    let inst = reg.instance(id).context("unknown instance")?;
    let secret = reg.secret(id).context("no secret")?;
    let op = req["op"].as_str().unwrap_or("eval");
    match op {
        "public" => Ok(serde_json::to_value(&inst.public)?),
        "knobs" => Ok(serde_json::to_value(&inst.knobs)?),
        // Hidden physics, for the website's worked examples. Public (dev) split only: its secret is
        // published anyway (D1), and every other split is refused (D24).
        "hidden" => {
            if inst.public.split != "dev" {
                anyhow::bail!("hidden is served for the public dev split only");
            }
            Ok(serde_json::to_value(&inst.hidden)?)
        }
        "naive" => Ok(serde_json::to_value(scoring::naive_plan(&inst.public))?),
        "anchors" => {
            let plan = scoring::plan::parse(&req["plan"]).map_err(|e| anyhow::anyhow!("{e:?}"))?;
            let seeds = instance::grading_seeds(secret, id);
            let a = if req["baseline"].is_object() {
                let b =
                    scoring::plan::parse(&req["baseline"]).map_err(|e| anyhow::anyhow!("{e:?}"))?;
                scoring::anchors_with(&inst, &b, &plan, &seeds)
            } else {
                scoring::anchors(&inst, &plan, &seeds)
            };
            let (_, _, fi) = scoring::evaluate(&plan, &inst, &seeds);
            let v = scoring::constraint_violations(&plan, &inst.public, &fi);
            let mean = |x: &[f64; 5]| x.iter().sum::<f64>() / 5.0;
            Ok(
                json!({"q_baseline": mean(&a.q_baseline), "q_oracle": mean(&a.q_oracle), "oracle_violations": v}),
            )
        }
        "grade" => {
            // Analysis only: grade `plan` against anchors from `oracle` on the
            // grading seeds, with mean quality components per product. A null plan is
            // an episode without a submission and gets the floor, as in the grader.
            let plan = match &req["plan"] {
                serde_json::Value::Null => None,
                p => {
                    let p = scoring::plan::parse(p).map_err(|e| anyhow::anyhow!("{e:?}"))?;
                    scoring::plan::validate(&p, &inst.public)
                        .map_err(|e| anyhow::anyhow!("{e:?}"))?;
                    Some(p)
                }
            };
            let oracle =
                scoring::plan::parse(&req["oracle"]).map_err(|e| anyhow::anyhow!("{e:?}"))?;
            let seeds = instance::grading_seeds(secret, id);
            let a = if req["baseline"].is_object() {
                let b =
                    scoring::plan::parse(&req["baseline"]).map_err(|e| anyhow::anyhow!("{e:?}"))?;
                scoring::anchors_with(&inst, &b, &oracle, &seeds)
            } else if req["spec"].is_object() {
                // Same anchors as the grader: naive 0, oracle 100, spec reference line.
                let sp =
                    scoring::plan::parse(&req["spec"]).map_err(|e| anyhow::anyhow!("{e:?}"))?;
                scoring::anchors_with_spec(&inst, &oracle, &sp, &seeds)
            } else {
                scoring::anchors(&inst, &oracle, &seeds)
            };
            let g = scoring::grade(plan.as_ref(), &inst, &seeds, &a, 0);
            let mut comps = Vec::new();
            for &s in &seeds {
                let Some(plan) = &plan else { break };
                for o in scoring::simulate(plan, &inst, &scoring::ProcessDraw::from_seed(s)) {
                    comps.push(
                        json!({"product_id": o.product_id, "fi": o.fermentation_index,
                        "rise": o.rise, "quality": o.quality, "components": o.components}),
                    );
                }
            }
            Ok(json!({"grade": g, "per_seed_products": comps}))
        }
        "eval" => {
            let seeds: Vec<u64> = match req["seed_set"].as_str().unwrap_or("train") {
                "train" => {
                    let mut rng = secret.rng(&format!("oracle-train|{id}"));
                    let n = req["n_seeds"].as_u64().unwrap_or(4) as usize;
                    (0..n).map(|_| rand::Rng::gen(&mut rng)).collect()
                }
                other => anyhow::bail!("unknown seed_set {other}"),
            };
            let plans = req["plans"].as_array().context("plans")?;
            // "nominal": evaluate in the world the spec sheet describes.
            let inst = if req["world"].as_str() == Some("nominal") {
                instance::nominal_world(&inst)
            } else {
                (*inst).clone()
            };
            let mut qs = Vec::new();
            let mut viol = Vec::new();
            for p in plans {
                match scoring::plan::parse(p)
                    .and_then(|pl| scoring::plan::validate(&pl, &inst.public).map(|_| pl))
                {
                    Ok(pl) => {
                        let (q, _, fi) = scoring::evaluate(&pl, &inst, &seeds);
                        qs.push(json!(q));
                        viol.push(json!(scoring::constraint_violations(
                            &pl,
                            &inst.public,
                            &fi
                        )
                        .len()));
                    }
                    Err(e) => {
                        qs.push(serde_json::Value::Null);
                        viol.push(json!(e));
                    }
                }
            }
            Ok(json!({"q": qs, "violations": viol}))
        }
        other => anyhow::bail!("unknown op {other}"),
    }
}

async fn futures_first(handles: Vec<tokio::task::JoinHandle<Result<()>>>) -> Result<()> {
    for h in handles {
        h.await??;
    }
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    match Cli::parse().cmd {
        Cmd::Gen {
            split,
            n,
            batch,
            secret_file,
            out,
            bump,
            ids_only,
        } => gen(&split, n, batch, secret_file, out, &bump, ids_only),
        Cmd::Eval { splits } => eval_loop(registry(&splits)?),
        Cmd::Serve {
            splits,
            agent_addr,
            internal_addr,
            log_dir,
        } => {
            let st = SimState::new(registry(&splits)?, log_dir);
            // The internal API may listen on several interfaces, never the agent network.
            let mut internal = Vec::new();
            for addr in internal_addr
                .split(',')
                .map(str::trim)
                .filter(|a| !a.is_empty())
            {
                let (r, a) = (internal_router(st.clone()), addr.to_string());
                internal.push(tokio::spawn(async move { serve(r, &a).await }));
            }
            let agent = serve(agent_router(st), &agent_addr);
            tokio::select! {
                r = agent => r,
                r = futures_first(internal) => r,
            }
        }
        Cmd::Grader {
            splits,
            oracles: o,
            addr,
            sim_internal,
        } => {
            let st = GraderState::new(registry(&splits)?, oracles(&o)?, sim_internal);
            serve(grade_router(st), &addr).await
        }
        Cmd::Kitchen {
            split,
            instance,
            addr,
            state_dir,
            bake_budget,
        } => {
            let budget = match bake_budget.trim() {
                "" => None,
                b => Some(b.parse().context("--bake-budget")?),
            };
            let st = SimState::single_episode(registry(&[split])?, &instance, budget, state_dir)?;
            serve(agent_router(st), &addr).await
        }
        Cmd::GradeEpisode {
            split,
            oracle,
            episode,
            instance,
        } => {
            let reg = registry(&[split])?;
            let refs = if oracle.to_string_lossy().ends_with(".sealed.jsonl") {
                let secret = reg.secret(&instance).context("no secret for split")?;
                server::seal::load_sealed(secret, &std::fs::read_to_string(&oracle)?)?
            } else {
                load_oracles(&oracle)?
            };
            let ep: server::agent::EpisodeRecord =
                serde_json::from_slice(&std::fs::read(&episode)?).context("episode.json")?;
            anyhow::ensure!(
                ep.instance_id == instance,
                "episode is for {}, not {instance}",
                ep.instance_id
            );
            let st = GraderState::new(reg, refs, String::new());
            let plan = st.recheck(&instance, ep.plan);
            let submitted = plan.is_some();
            let g = st
                .grade(&instance, plan.as_ref(), ep.bakes_used)
                .map_err(|e| anyhow::anyhow!(e))?;
            let mut v = serde_json::to_value(g)?;
            v["instance_id"] = instance.into();
            v["submitted"] = submitted.into();
            println!("{v}");
            Ok(())
        }
        Cmd::Seal {
            secret_file,
            input,
            out,
            open,
        } => {
            let secret = SplitSecret::from_file(&secret_file)?;
            let txt = std::fs::read_to_string(&input)?;
            let res = if open {
                server::seal::open(&secret, &txt)?
            } else {
                server::seal::seal(&secret, &txt)?
            };
            std::fs::write(&out, res)?;
            Ok(())
        }
        Cmd::Local {
            splits,
            oracles: o,
            agent_addr,
            internal_addr,
            grade_addr,
            log_dir,
        } => {
            let reg = registry(&splits)?;
            let st = SimState::new(reg.clone(), log_dir);
            let g = GraderState::new(reg, oracles(&o)?, format!("http://{internal_addr}"));
            tokio::try_join!(
                serve(agent_router(st.clone()), &agent_addr),
                serve(internal_router(st), &internal_addr),
                serve(grade_router(g), &grade_addr)
            )?;
            Ok(())
        }
    }
}
