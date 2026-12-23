//! Physical constants and input ranges.
//!
//! Every constant marked `// TUNABLE` is a placeholder chosen for internal
//! consistency of the benchmark, not for real-world accuracy.

/// A closed range used for clamping and validation.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Range {
    pub lo: f64,
    pub hi: f64,
}

impl Range {
    pub const fn new(lo: f64, hi: f64) -> Self {
        Self { lo, hi }
    }
    pub fn clamp(&self, x: f64) -> f64 {
        if x.is_nan() {
            return self.lo;
        }
        x.clamp(self.lo, self.hi)
    }
    pub fn contains(&self, x: f64) -> bool {
        x.is_finite() && x >= self.lo && x <= self.hi
    }
}

// ---------------------------------------------------------------- input ranges
pub const HYDRATION_PCT: Range = Range::new(50.0, 85.0);
pub const SALT_PCT: Range = Range::new(0.0, 4.0);
pub const YEAST_PCT: Range = Range::new(0.0, 3.0);
pub const STEP_TEMP_C: Range = Range::new(-5.0, 40.0);
pub const SETPOINT_C: Range = Range::new(150.0, 600.0);
pub const DECK_DOME_RATIO: Range = Range::new(0.05, 0.95);
pub const BAKE_SECONDS: Range = Range::new(10.0, 1200.0);
/// Longest schedule accepted, in minutes (one week).
pub const MAX_SCHEDULE_MIN: f64 = 10_080.0;
pub const PREFERMENT_FLOUR_PCT: Range = Range::new(0.0, 100.0);
/// Fermentation progress per unit of flour share and ripeness. It must not level
/// off within reach: a plateau is a head start that no hidden parameter moves.
pub const PREFERMENT_LEAVENING: f64 = 0.5; // TUNABLE
pub const PREFERMENT_HOURS: Range = Range::new(0.0, 72.0);
pub const PROTEIN_PCT: Range = Range::new(7.0, 16.0);

// ---------------------------------------------------------------- fermentation
pub const R_GAS: f64 = 8.314;
pub const EA_YEAST_J_MOL: f64 = 60_000.0; // TUNABLE: activation energy of yeast activity
pub const T_REF_K: f64 = 297.15; // 24 °C reference temperature
/// Fermentation progress per minute at 24 °C for 0.08 % instant dry yeast,
/// vitality 1.0, salt 2.0 %. Chosen so a classic 2 h bulk + 24 h cold retard +
/// 3 h temper lands near tau = 1.
pub const K_REF_PER_MIN: f64 = 0.0018; // TUNABLE
pub const YEAST_REF_PCT: f64 = 0.08; // TUNABLE
pub const YEAST_EXPONENT: f64 = 0.8; // TUNABLE: sub-linear dose response
pub const SALT_INHIBITION_PER_PCT: f64 = 0.12; // TUNABLE
pub const SALT_REF_PCT: f64 = 2.0;
/// Potency of each yeast type relative to instant dry yeast.
pub const YEAST_FACTOR_IDY: f64 = 1.0; // TUNABLE
pub const YEAST_FACTOR_ADY: f64 = 0.75; // TUNABLE
pub const YEAST_FACTOR_FRESH: f64 = 0.36; // TUNABLE
/// Above this dough temperature yeast activity collapses (heat stress).
pub const YEAST_HEAT_STRESS_C: f64 = 36.0; // TUNABLE
/// First-order time constant for dough temperature to follow its surroundings.
pub const DOUGH_THERMAL_TAU_MIN: f64 = 45.0; // TUNABLE
/// Below this dough temperature yeast is dormant.
pub const YEAST_DORMANT_C: f64 = 0.0; // TUNABLE

// ---------------------------------------------------------------- rise curve
pub const GOMPERTZ_LAG: f64 = 0.12; // TUNABLE: lag in tau units
/// Specific growth parameter: mu = GOMPERTZ_M * (V_max - 1).
pub const GOMPERTZ_M: f64 = 1.51; // TUNABLE
pub const VMAX_BASE: f64 = 1.6; // TUNABLE
pub const VMAX_PER_STRENGTH: f64 = 1.4; // TUNABLE
/// Over-proof starts at tau_peak * (1 + delta).
pub const OVERPROOF_DELTA: f64 = 0.25; // TUNABLE
pub const OVERPROOF_DECAY: f64 = 2.0; // TUNABLE
pub const OVERPROOF_EXT_COLLAPSE: f64 = 3.0; // TUNABLE

// ---------------------------------------------------------------- gluten
pub const EA_PROTEASE_J_MOL: f64 = 45_000.0; // TUNABLE
pub const GLUTEN_OPT_HYDRATION: f64 = 65.0; // TUNABLE
pub const GLUTEN_MIX_TAU_MIN: f64 = 10.0; // TUNABLE
pub const GLUTEN_REST_TAU_H: f64 = 6.0; // TUNABLE
pub const STRENGTH_RANGE: Range = Range::new(0.0, 1.5);
pub const EXTENSIBILITY_RANGE: Range = Range::new(0.0, 1.6);

// ---------------------------------------------------------------- bake
pub const C_TOP: f64 = 0.0181; // TUNABLE: top heat transfer per second at 450 °C, dome share 0.55
pub const C_BOTTOM: f64 = 0.0178; // TUNABLE: deck heat transfer per second at 450 °C, ratio 0.45
pub const BAKE_REF_C: f64 = 450.0;
pub const TOP_TEMP_EXPONENT: f64 = 2.5; // TUNABLE
pub const BOTTOM_TEMP_EXPONENT: f64 = 2.0; // TUNABLE
pub const SHARE_EXPONENT: f64 = 0.7; // TUNABLE
pub const HYDRATION_BAKE_DAMPING: f64 = 0.8; // TUNABLE
pub const CHAR_TOP_ONSET: f64 = 0.80; // TUNABLE
pub const CHAR_TOP_SCALE: f64 = 5.0; // TUNABLE
pub const CHAR_BOTTOM_ONSET: f64 = 0.92; // TUNABLE
pub const CHAR_BOTTOM_SCALE: f64 = 4.0; // TUNABLE
pub const CHAR_MAX: f64 = 2.0;
pub const SPRING_COEF: f64 = 0.35; // TUNABLE
