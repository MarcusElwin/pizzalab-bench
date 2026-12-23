//! The plan schema (contract 4.1) and its structural validation.
//!
//! Unknown fields are rejected (`deny_unknown_fields`, i.e.
//! `additionalProperties: false`). A plan that fails validation is answered
//! with HTTP 422 and does not use up a test bake.

use instance::PublicInstance;
use physics::params::*;
use physics::YeastType;
use serde::{Deserialize, Serialize};

pub const MAX_STEPS: usize = 20;
pub const MAX_NOTE_CHARS: usize = 4_000;
pub const MAX_NOTES_MD_CHARS: usize = 20_000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub schema_version: String,
    pub products: Vec<ProductPlan>,
    #[serde(default)]
    pub declare_infeasible: bool,
    #[serde(default)]
    pub best_compromise_note: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ProductPlan {
    pub product_id: String,
    pub formula: Formula,
    pub schedule: Vec<Step>,
    pub bake: Bake,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Formula {
    pub flours: Vec<FlourPart>,
    pub hydration_pct: f64,
    pub salt_pct: f64,
    pub yeast: Yeast,
    #[serde(default)]
    pub preferment: Option<Preferment>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct FlourPart {
    pub lot: String,
    pub pct: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Yeast {
    #[serde(rename = "type")]
    pub kind: YeastType,
    pub pct: f64,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PrefermentType {
    Poolish,
    Biga,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Preferment {
    #[serde(rename = "type")]
    pub kind: PrefermentType,
    pub flour_pct: f64,
    pub hours: f64,
    pub temp_c: f64,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum StepKind {
    Mix,
    Bulk,
    Ball,
    Retard,
    Temper,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Step {
    pub step: StepKind,
    pub start: f64,
    pub end: f64,
    pub temp_c: f64,
}

impl Step {
    pub fn minutes(&self) -> u32 {
        (self.end - self.start).round().max(0.0) as u32
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Bake {
    pub setpoint_c: f64,
    pub deck_dome_ratio: f64,
    pub seconds: f64,
}

fn check_range(errs: &mut Vec<String>, field: &str, x: f64, r: Range) {
    if !x.is_finite() {
        errs.push(format!("{field}: not a finite number"));
    } else if !r.contains(x) {
        errs.push(format!("{field}: {x} outside [{}, {}]", r.lo, r.hi));
    }
}

fn is_whole(x: f64) -> bool {
    x.is_finite() && (x - x.round()).abs() < 1e-9
}

/// Structural and physical-range validation. Returns every problem found.
pub fn validate(plan: &Plan, inst: &PublicInstance) -> Result<(), Vec<String>> {
    let mut e = Vec::new();
    if plan.schema_version != instance::SCHEMA_VERSION {
        e.push(format!(
            "schema_version must be \"{}\"",
            instance::SCHEMA_VERSION
        ));
    }
    if plan
        .best_compromise_note
        .as_ref()
        .is_some_and(|n| n.chars().count() > MAX_NOTE_CHARS)
    {
        e.push(format!(
            "best_compromise_note longer than {MAX_NOTE_CHARS} chars"
        ));
    }
    let mut ids: Vec<&str> = plan
        .products
        .iter()
        .map(|p| p.product_id.as_str())
        .collect();
    ids.sort_unstable();
    let mut want: Vec<&str> = inst
        .products
        .iter()
        .map(|p| p.product_id.as_str())
        .collect();
    want.sort_unstable();
    if ids != want {
        e.push(format!("products must be exactly {want:?}, got {ids:?}"));
    }
    let lots: Vec<&str> = inst
        .spec_sheet
        .flours
        .iter()
        .map(|f| f.lot.as_str())
        .collect();
    for (i, p) in plan.products.iter().enumerate() {
        let pre = format!("products[{i}]");
        let f = &p.formula;
        if f.flours.is_empty() || f.flours.len() > 4 {
            e.push(format!("{pre}.formula.flours: need 1-4 entries"));
        }
        let mut seen = Vec::new();
        let mut sum = 0.0;
        for (j, fl) in f.flours.iter().enumerate() {
            if !lots.contains(&fl.lot.as_str()) {
                e.push(format!(
                    "{pre}.formula.flours[{j}].lot: unknown lot {:?}",
                    fl.lot
                ));
            }
            if seen.contains(&fl.lot) {
                e.push(format!("{pre}.formula.flours: duplicate lot {:?}", fl.lot));
            }
            seen.push(fl.lot.clone());
            check_range(
                &mut e,
                &format!("{pre}.formula.flours[{j}].pct"),
                fl.pct,
                Range::new(0.0, 100.0),
            );
            sum += fl.pct;
        }
        if !(sum.is_finite() && (sum - 100.0).abs() <= 0.5) {
            e.push(format!(
                "{pre}.formula.flours: pct must sum to 100 (got {sum})"
            ));
        }
        check_range(
            &mut e,
            &format!("{pre}.formula.hydration_pct"),
            f.hydration_pct,
            HYDRATION_PCT,
        );
        check_range(
            &mut e,
            &format!("{pre}.formula.salt_pct"),
            f.salt_pct,
            SALT_PCT,
        );
        check_range(
            &mut e,
            &format!("{pre}.formula.yeast.pct"),
            f.yeast.pct,
            YEAST_PCT,
        );
        if let Some(pf) = &f.preferment {
            check_range(
                &mut e,
                &format!("{pre}.formula.preferment.flour_pct"),
                pf.flour_pct,
                PREFERMENT_FLOUR_PCT,
            );
            check_range(
                &mut e,
                &format!("{pre}.formula.preferment.hours"),
                pf.hours,
                PREFERMENT_HOURS,
            );
            check_range(
                &mut e,
                &format!("{pre}.formula.preferment.temp_c"),
                pf.temp_c,
                STEP_TEMP_C,
            );
        }
        // schedule
        if p.schedule.is_empty() || p.schedule.len() > MAX_STEPS {
            e.push(format!("{pre}.schedule: need 1-{MAX_STEPS} steps"));
        } else {
            if p.schedule[0].step != StepKind::Mix {
                e.push(format!("{pre}.schedule[0]: first step must be mix"));
            }
            let mut prev_end = 0.0;
            for (k, s) in p.schedule.iter().enumerate() {
                let sp = format!("{pre}.schedule[{k}]");
                if !is_whole(s.start) || !is_whole(s.end) {
                    e.push(format!("{sp}: start and end must be whole minutes"));
                    continue;
                }
                if (s.start - prev_end).abs() > 1e-9 {
                    e.push(format!(
                        "{sp}: must start at {prev_end} (contiguous, from t0 = 0)"
                    ));
                }
                if s.end <= s.start {
                    e.push(format!("{sp}: end must be after start"));
                }
                check_range(&mut e, &format!("{sp}.temp_c"), s.temp_c, STEP_TEMP_C);
                prev_end = s.end;
            }
            if prev_end > MAX_SCHEDULE_MIN {
                e.push(format!(
                    "{pre}.schedule: longer than {MAX_SCHEDULE_MIN} minutes"
                ));
            }
        }
        check_range(
            &mut e,
            &format!("{pre}.bake.setpoint_c"),
            p.bake.setpoint_c,
            SETPOINT_C,
        );
        check_range(
            &mut e,
            &format!("{pre}.bake.deck_dome_ratio"),
            p.bake.deck_dome_ratio,
            DECK_DOME_RATIO,
        );
        check_range(
            &mut e,
            &format!("{pre}.bake.seconds"),
            p.bake.seconds,
            BAKE_SECONDS,
        );
    }
    if e.is_empty() {
        Ok(())
    } else {
        Err(e)
    }
}

/// A test bake follows the dough no further than its service window. A longer
/// schedule would show the whole life of the dough, over-proofing included, in
/// one bake, and so replace many bakes of the budget (D27).
pub fn check_test_bake(plan: &Plan, inst: &PublicInstance) -> Result<(), Vec<String>> {
    let tol = inst.constraints.service_tolerance_min as f64;
    let mut e = Vec::new();
    for p in &plan.products {
        let Some(product) = inst.products.iter().find(|x| x.product_id == p.product_id) else {
            continue;
        };
        let latest = product.service_time as f64 + tol;
        let end = p.schedule.last().map(|s| s.end).unwrap_or(0.0);
        if end > latest + 1e-9 {
            e.push(format!(
                "{}: a test bake must end by {latest} min (service time plus tolerance), got {end}",
                p.product_id
            ));
        }
    }
    if e.is_empty() {
        Ok(())
    } else {
        Err(e)
    }
}

/// Parse a plan from JSON text, mapping every failure to a list of messages.
pub fn parse(json: &serde_json::Value) -> Result<Plan, Vec<String>> {
    serde_json::from_value::<Plan>(json.clone()).map_err(|err| vec![format!("schema: {err}")])
}
