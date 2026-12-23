//! Pure physics for Pizza Lab: fermentation, rise, gluten and bake.
//!
//! Every function here is deterministic, has no I/O and never consults an
//! LLM. Inputs are clamped to the ranges in [`params`]; outputs are finite and
//! bounded for every clamped input (see the property tests).

pub mod params;

use params::*;
use serde::{Deserialize, Serialize};

/// Yeast product used in the formula.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum YeastType {
    IDY,
    ADY,
    #[serde(rename = "fresh")]
    Fresh,
}

impl YeastType {
    pub fn potency(self) -> f64 {
        match self {
            YeastType::IDY => YEAST_FACTOR_IDY,
            YeastType::ADY => YEAST_FACTOR_ADY,
            YeastType::Fresh => YEAST_FACTOR_FRESH,
        }
    }
}

/// A span of the schedule at a constant surrounding temperature.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Segment {
    pub minutes: u32,
    pub ambient_c: f64,
}

/// Arrhenius factor relative to 24 °C.
pub fn arrhenius(temp_c: f64, ea_j_mol: f64) -> f64 {
    let t = STEP_TEMP_C.clamp(temp_c) + 273.15;
    (-(ea_j_mol / R_GAS) * (1.0 / t - 1.0 / T_REF_K)).exp()
}

/// Fermentation rate per minute at the reference temperature.
pub fn yeast_rate(yeast: YeastType, yeast_pct: f64, salt_pct: f64, vitality: f64) -> f64 {
    let pct = YEAST_PCT.clamp(yeast_pct);
    let salt = SALT_PCT.clamp(salt_pct);
    let vitality = vitality.clamp(0.0, 3.0);
    let dose = (pct * yeast.potency() / YEAST_REF_PCT).powf(YEAST_EXPONENT);
    let salt_factor = (-SALT_INHIBITION_PER_PCT * (salt - SALT_REF_PCT)).exp();
    K_REF_PER_MIN * dose * salt_factor * vitality
}

/// Fermentation progress a preferment brings into the dough. Proportional to its
/// ripeness, so an over-ripe preferment over-proofs the dough (D27).
pub fn preferment_progress(flour_share: f64, ripeness: f64) -> f64 {
    if !ripeness.is_finite() {
        return 0.0;
    }
    PREFERMENT_LEAVENING * flour_share.clamp(0.0, 1.0) * ripeness.max(0.0)
}

/// Rate multiplier for a given dough temperature. Monotone non-decreasing.
pub fn temperature_factor(dough_c: f64) -> f64 {
    if dough_c <= YEAST_DORMANT_C {
        0.0
    } else {
        arrhenius(dough_c, EA_YEAST_J_MOL)
    }
}

/// Minute-by-minute trace of a schedule.
#[derive(Debug, Clone)]
pub struct FermentTrace {
    /// Fermentation progress at each minute boundary (len = minutes + 1).
    pub tau: Vec<f64>,
    /// Dough temperature at each minute boundary (len = minutes + 1).
    pub dough_c: Vec<f64>,
    /// Protease exposure in 24 °C-equivalent hours.
    pub protease_hours: f64,
}

impl FermentTrace {
    pub fn tau_end(&self) -> f64 {
        *self.tau.last().unwrap_or(&0.0)
    }
    pub fn dough_end_c(&self) -> f64 {
        *self.dough_c.last().unwrap_or(&20.0)
    }
}

/// Integrate fermentation over a piecewise-constant temperature schedule at
/// 1-minute steps. Dough temperature follows the surroundings with a first-order lag.
pub fn ferment(
    segments: &[Segment],
    rate_ref: f64,
    initial_dough_c: f64,
    tau0: f64,
) -> FermentTrace {
    let total: usize = segments
        .iter()
        .map(|s| s.minutes as usize)
        .sum::<usize>()
        .min(MAX_SCHEDULE_MIN as usize);
    let mut tau = Vec::with_capacity(total + 1);
    let mut dough = Vec::with_capacity(total + 1);
    let alpha = 1.0 - (-1.0 / DOUGH_THERMAL_TAU_MIN).exp();
    let rate = if rate_ref.is_finite() {
        rate_ref.max(0.0)
    } else {
        0.0
    };
    let mut t_d = STEP_TEMP_C.clamp(initial_dough_c);
    let mut acc = if tau0.is_finite() {
        tau0.clamp(0.0, 5.0)
    } else {
        0.0
    };
    let mut protease = 0.0;
    tau.push(acc);
    dough.push(t_d);
    let mut steps = 0usize;
    'outer: for seg in segments {
        let amb = STEP_TEMP_C.clamp(seg.ambient_c);
        for _ in 0..seg.minutes {
            if steps >= total {
                break 'outer;
            }
            let next = t_d + (amb - t_d) * alpha;
            let mid = 0.5 * (t_d + next);
            acc += rate * temperature_factor(mid);
            protease += arrhenius(mid, EA_PROTEASE_J_MOL) / 60.0;
            t_d = next;
            tau.push(acc);
            dough.push(t_d);
            steps += 1;
        }
    }
    FermentTrace {
        tau,
        dough_c: dough,
        protease_hours: protease,
    }
}

/// Maximum rise ratio for a given gluten strength.
pub fn vmax(strength: f64) -> f64 {
    VMAX_BASE + VMAX_PER_STRENGTH * STRENGTH_RANGE.clamp(strength)
}

/// Gompertz rise ratio as a function of fermentation progress (no over-proof).
pub fn gompertz_rise(tau: f64, vmax: f64) -> f64 {
    let tau = if tau.is_finite() { tau.max(0.0) } else { 0.0 };
    let vm = vmax.clamp(1.01, 5.0);
    let inner = GOMPERTZ_M * std::f64::consts::E * (GOMPERTZ_LAG - tau) + 1.0;
    1.0 + (vm - 1.0) * (-(inner.min(50.0)).exp()).exp()
}

/// Progress at which over-proof begins.
pub fn tau_overproof(tau_peak: f64) -> f64 {
    tau_peak.max(0.05) * (1.0 + OVERPROOF_DELTA)
}

pub fn is_overproofed(tau: f64, tau_peak: f64) -> bool {
    tau > tau_overproof(tau_peak)
}

/// Rise ratio including the collapse after over-proof.
pub fn rise_ratio(tau: f64, vmax: f64, tau_peak: f64) -> f64 {
    let tau = if tau.is_finite() { tau.max(0.0) } else { 0.0 };
    let t_over = tau_overproof(tau_peak);
    if tau <= t_over {
        gompertz_rise(tau, vmax)
    } else {
        let v_over = gompertz_rise(t_over, vmax);
        let excess = (tau - t_over) / tau_peak.max(0.05);
        1.0 + (v_over - 1.0) * (-OVERPROOF_DECAY * excess).exp()
    }
}

/// Gluten strength after mixing, resting and protease degradation.
pub fn gluten_strength(
    protein_pct: f64,
    hydration_pct: f64,
    mix_minutes: f64,
    total_hours: f64,
    protease_per_hour: f64,
    protease_hours: f64,
) -> f64 {
    let protein = PROTEIN_PCT.clamp(protein_pct);
    let hyd = HYDRATION_PCT.clamp(hydration_pct);
    let pf = ((protein - 8.0) / 5.0).clamp(0.1, 1.3);
    let hf = 1.0 - ((hyd - GLUTEN_OPT_HYDRATION) / 40.0).powi(2);
    let mix = 0.5 + 0.5 * (1.0 - (-mix_minutes.max(0.0) / GLUTEN_MIX_TAU_MIN).exp());
    let rest = 0.6 + 0.4 * (1.0 - (-total_hours.max(0.0) / GLUTEN_REST_TAU_H).exp());
    let degr = (-(protease_per_hour.clamp(0.0, 1.0) * protease_hours.clamp(0.0, 1e4))).exp();
    STRENGTH_RANGE.clamp(pf * hf * mix * rest * degr)
}

/// Extensibility of a ball at stretch time.
pub fn extensibility(
    strength: f64,
    hydration_pct: f64,
    stretch_temp_c: f64,
    tau: f64,
    tau_peak: f64,
    preferment_bonus: f64,
) -> f64 {
    let hyd = HYDRATION_PCT.clamp(hydration_pct);
    let s = STRENGTH_RANGE.clamp(strength);
    let tau = if tau.is_finite() { tau.max(0.0) } else { 0.0 };
    let tp = tau_peak.max(0.05);
    let temp = STEP_TEMP_C.clamp(stretch_temp_c);
    let mut e = 0.25 + (hyd - 55.0) / 30.0 + 0.35 * (tau / tp).min(1.1) - 0.5 * (s - 0.7).max(0.0)
        + 0.015 * (temp - 20.0)
        + preferment_bonus.clamp(0.0, 0.3);
    let t_over = tau_overproof(tp);
    if tau > t_over {
        e *= (-OVERPROOF_EXT_COLLAPSE * (tau - t_over) / tp).exp();
    }
    EXTENSIBILITY_RANGE.clamp(e)
}

/// Fermentation (digestibility) index.
pub fn fermentation_index(tau: f64, tau_target: f64) -> f64 {
    if !tau.is_finite() {
        return 0.0;
    }
    (tau / tau_target.max(0.05)).clamp(0.0, 1.5)
}

/// Hidden oven behaviour.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct OvenState {
    pub setpoint_offset_c: f64,
    pub top_mult: f64,
    pub bottom_mult: f64,
}

impl Default for OvenState {
    fn default() -> Self {
        Self {
            setpoint_offset_c: 0.0,
            top_mult: 1.0,
            bottom_mult: 1.0,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct BakeOutcome {
    pub actual_c: f64,
    /// Top browning in [0, 1].
    pub colour: f64,
    /// Bottom doneness in [0, 1].
    pub bottom: f64,
    /// Char index in [0, CHAR_MAX].
    pub char_index: f64,
}

/// Lumped two-sided heat transfer.
pub fn bake(
    setpoint_c: f64,
    deck_dome_ratio: f64,
    seconds: f64,
    hydration_pct: f64,
    oven: &OvenState,
) -> BakeOutcome {
    let set = SETPOINT_C.clamp(setpoint_c);
    let ratio = DECK_DOME_RATIO.clamp(deck_dome_ratio);
    let secs = BAKE_SECONDS.clamp(seconds);
    let hyd = HYDRATION_PCT.clamp(hydration_pct);
    let actual = (set + oven.setpoint_offset_c.clamp(-100.0, 100.0)).clamp(100.0, 650.0);
    let rel = actual / BAKE_REF_C;
    let damp = 1.0 - HYDRATION_BAKE_DAMPING * (hyd - 62.0) / 100.0;
    let h_top = C_TOP
        * oven.top_mult.clamp(0.3, 3.0)
        * rel.powf(TOP_TEMP_EXPONENT)
        * ((1.0 - ratio) / 0.55).powf(SHARE_EXPONENT)
        * damp;
    let h_bot = C_BOTTOM
        * oven.bottom_mult.clamp(0.3, 3.0)
        * rel.powf(BOTTOM_TEMP_EXPONENT)
        * (ratio / 0.45).powf(SHARE_EXPONENT)
        * damp;
    let colour = 1.0 - (-h_top * secs).exp();
    let bottom = 1.0 - (-h_bot * secs).exp();
    let char_index = ((colour - CHAR_TOP_ONSET).max(0.0) * CHAR_TOP_SCALE
        + (bottom - CHAR_BOTTOM_ONSET).max(0.0) * CHAR_BOTTOM_SCALE)
        .clamp(0.0, CHAR_MAX);
    BakeOutcome {
        actual_c: actual,
        colour,
        bottom,
        char_index,
    }
}

/// Oven spring: extra rise in the oven, as a fraction of the ball height.
pub fn oven_spring(rise: f64, strength: f64, actual_c: f64, overproofed: bool) -> f64 {
    let base = SPRING_COEF * (rise.clamp(1.0, 5.0) - 1.0) * STRENGTH_RANGE.clamp(strength).min(1.1);
    let heat = (actual_c.clamp(100.0, 650.0) / BAKE_REF_C).sqrt();
    let penalty = if overproofed { 0.5 } else { 1.0 };
    (base * heat * penalty).clamp(0.0, 2.0)
}

#[cfg(test)]
mod tests;
