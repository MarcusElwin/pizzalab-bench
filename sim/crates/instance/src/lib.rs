//! Instance generation: HMAC-SHA256(split_secret, instance_id) seeds a ChaCha20
//! stream that draws the hidden physics, the knobs and the public brief.
//!
//! Nothing in the public part of an instance (brief, spec sheet, constraints,
//! manifest entry) reveals the hidden parameters, the difficulty stratum or
//! whether the instance is infeasible.

pub mod brief;
pub mod strata;

use hmac::{Hmac, Mac};
use physics::{OvenState, YeastType};
use rand::{Rng, SeedableRng};
use rand_chacha::ChaCha20Rng;
use serde::{Deserialize, Serialize};
use sha2::Sha256;

pub const CANARY: &str = "PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08";
pub const SCHEMA_VERSION: &str = "1";

/// Public secret for the `dev` split. The dev split is fully public by design
/// (see docs/decisions.md); every other split reads its secret from a file
/// that is never committed.
pub const DEV_SECRET: &[u8] = b"pizzalab-dev-split-v0.1-public";

type HmacSha256 = Hmac<Sha256>;

/// A split secret. Debug output is redacted so it cannot leak through logs.
#[derive(Clone)]
pub struct SplitSecret(Vec<u8>);

impl std::fmt::Debug for SplitSecret {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("SplitSecret(<redacted>)")
    }
}

impl SplitSecret {
    pub fn new(bytes: impl Into<Vec<u8>>) -> Self {
        Self(bytes.into())
    }
    pub fn dev() -> Self {
        Self(DEV_SECRET.to_vec())
    }
    /// Read a secret file; surrounding whitespace is ignored.
    pub fn from_file(path: &std::path::Path) -> std::io::Result<Self> {
        let raw = std::fs::read(path)?;
        let s = String::from_utf8_lossy(&raw).trim().as_bytes().to_vec();
        if s.len() < 16 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                "secret shorter than 16 bytes",
            ));
        }
        Ok(Self(s))
    }
    pub fn hmac(&self, msg: &str) -> [u8; 32] {
        let mut mac = HmacSha256::new_from_slice(&self.0).expect("hmac accepts any key length");
        mac.update(msg.as_bytes());
        mac.finalize().into_bytes().into()
    }
    pub fn rng(&self, msg: &str) -> ChaCha20Rng {
        ChaCha20Rng::from_seed(self.hmac(msg))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Family {
    DoughDesign,
    ServiceSchedule,
    OvenTuning,
    FullService,
}

impl Family {
    pub const ALL: [Family; 4] = [
        Family::DoughDesign,
        Family::ServiceSchedule,
        Family::OvenTuning,
        Family::FullService,
    ];
    pub fn as_str(self) -> &'static str {
        match self {
            Family::DoughDesign => "dough_design",
            Family::ServiceSchedule => "service_schedule",
            Family::OvenTuning => "oven_tuning",
            Family::FullService => "full_service",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Difficulty {
    Easy,
    Medium,
    Hard,
}

impl Difficulty {
    pub const ALL: [Difficulty; 3] = [Difficulty::Easy, Difficulty::Medium, Difficulty::Hard];
    fn idx(self) -> usize {
        self as usize
    }
}

/// Difficulty knobs. Private: never sent to the agent.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Knobs {
    pub family: Family,
    pub difficulty: Difficulty,
    pub infeasible: bool,
    pub ood: bool,
    pub n_hidden: u32,
    pub noise_sigma: f64,
    pub bake_budget: u32,
    pub spec_error: f64,
    pub fridge_drift_c: f64,
    pub n_products: u32,
    pub staggered: bool,
}

/// Which hidden parameters exist. A parameter not selected stays at its nominal
/// value and the spec sheet is right about it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HiddenKind {
    YeastVitality,
    FridgeOffset,
    AmbientOffset,
    OvenOffset,
    OvenTop,
    OvenBottom,
    FlourProtein,
    FlourProtease,
}

fn family_priority(f: Family) -> [HiddenKind; 8] {
    use HiddenKind::*;
    match f {
        Family::DoughDesign => [
            FlourProtease,
            FlourProtein,
            YeastVitality,
            AmbientOffset,
            FridgeOffset,
            OvenOffset,
            OvenTop,
            OvenBottom,
        ],
        Family::ServiceSchedule => [
            FridgeOffset,
            YeastVitality,
            AmbientOffset,
            FlourProtease,
            FlourProtein,
            OvenOffset,
            OvenTop,
            OvenBottom,
        ],
        Family::OvenTuning => [
            OvenOffset,
            OvenTop,
            OvenBottom,
            YeastVitality,
            FlourProtein,
            FridgeOffset,
            AmbientOffset,
            FlourProtease,
        ],
        Family::FullService => [
            FridgeOffset,
            OvenOffset,
            FlourProtease,
            YeastVitality,
            OvenTop,
            OvenBottom,
            FlourProtein,
            AmbientOffset,
        ],
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FlourLotHidden {
    pub lot: String,
    pub protein_pct: f64,
    pub protease_per_hour: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ProductHidden {
    pub product_id: String,
    /// Fermentation progress at which this dough peaks.
    pub tau_peak: f64,
    /// Fermentation progress for ideal digestibility (FI = 1).
    pub tau_target: f64,
}

/// Hidden physics. Private.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Hidden {
    pub kinds: Vec<HiddenKind>,
    pub yeast_vitality: f64,
    pub fridge_offset_c: f64,
    pub ambient_offset_c: f64,
    pub oven: OvenState,
    pub flours: Vec<FlourLotHidden>,
    pub products: Vec<ProductHidden>,
}

impl Hidden {
    pub fn flour(&self, lot: &str) -> Option<&FlourLotHidden> {
        self.flours.iter().find(|f| f.lot == lot)
    }
    pub fn product(&self, id: &str) -> Option<&ProductHidden> {
        self.products.iter().find(|p| p.product_id == id)
    }
}

/// Style targets the owner asks for. Public.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Targets {
    pub rise_ratio: f64,
    pub extensibility_window: [f64; 2],
    pub colour_index: f64,
    pub bottom_doneness: f64,
    pub max_char_index: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Product {
    pub product_id: String,
    pub style: String,
    /// Minutes after t0 at which this product must go into the oven.
    pub service_time: u32,
    pub targets: Targets,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Constraints {
    pub salt_pct: [f64; 2],
    pub max_yeast_pct: f64,
    pub allowed_yeast: Vec<YeastType>,
    pub allowed_flour_lots: Vec<String>,
    pub max_setpoint_c: f64,
    /// Temperatures for every non-retard step (proofing cabinet range).
    pub room_temp_c: [f64; 2],
    /// Temperature setpoints accepted by the fridge.
    pub retard_temp_c: [f64; 2],
    /// Longest the fridge is available for one product, if limited.
    pub max_retard_minutes: Option<u32>,
    pub preferment_allowed: bool,
    /// Minimum fermentation (digestibility) index the owner requires, if any.
    pub min_fermentation_index: Option<f64>,
    /// The schedule must end within this many minutes of the service time.
    pub service_tolerance_min: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SpecFlour {
    pub lot: String,
    pub protein_pct: f64,
    pub note: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SpecSheet {
    pub flours: Vec<SpecFlour>,
    pub yeast_note: String,
    pub fridge_note: String,
    pub oven_note: String,
    pub kitchen_note: String,
}

/// Everything the agent may see.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct PublicInstance {
    pub canary: String,
    pub schema_version: String,
    pub instance_id: String,
    pub split: String,
    pub family: Family,
    pub brief_md: String,
    pub spec_sheet: SpecSheet,
    pub constraints: Constraints,
    pub bake_budget: u32,
    pub products: Vec<Product>,
    /// Service time of the first product, for convenience.
    pub service_time: u32,
}

impl PublicInstance {
    /// This kitchen as an agent with another bake budget sees it.
    pub fn with_bake_budget(&self, n: u32) -> Self {
        let mut p = self.clone();
        p.brief_md = brief::with_budget(&self.brief_md, self.bake_budget, n);
        p.bake_budget = n;
        p
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Instance {
    pub public: PublicInstance,
    pub knobs: Knobs,
    pub hidden: Hidden,
}

/// Public manifest entry. Contains no knob that reveals the answer.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ManifestEntry {
    pub instance_id: String,
    pub index: u32,
    pub revision: u32,
    pub family: Family,
}

pub fn instance_id(split: &str, index: u32) -> String {
    format!("{split}-{index:04}")
}

fn seed_label(id: &str, revision: u32) -> String {
    if revision == 0 {
        id.to_string()
    } else {
        format!("{id}#r{revision}")
    }
}

/// Five grading seeds the agent never observes.
pub fn grading_seeds(secret: &SplitSecret, instance_id: &str) -> [u64; 5] {
    let mut rng = secret.rng(&format!("grade|{instance_id}"));
    [rng.gen(), rng.gen(), rng.gen(), rng.gen(), rng.gen()]
}

/// The world as the spec sheet describes it: every hidden parameter at its
/// stated or nominal value, and each dough's peak at the middle of its prior
/// range. Used to build the "trust the spec sheet" reference plan.
pub fn nominal_world(inst: &Instance) -> Instance {
    let mut w = inst.clone();
    let h = &mut w.hidden;
    h.yeast_vitality = 1.0;
    h.fridge_offset_c = 0.0;
    h.ambient_offset_c = 0.0;
    h.oven = physics::OvenState::default();
    for f in h.flours.iter_mut() {
        if let Some((_, prot, protease)) = LOTS.iter().find(|(l, _, _)| *l == f.lot) {
            f.protein_pct = *prot;
            f.protease_per_hour = *protease;
        }
    }
    for p in h.products.iter_mut() {
        p.tau_peak = 1.025;
        p.tau_target = 1.025 * 0.95;
    }
    w
}

const LOTS: [(&str, f64, f64); 4] = [
    // lot, nominal protein, nominal protease per hour
    ("A", 11.0, 0.004),
    ("B", 12.5, 0.006),
    ("C", 13.5, 0.008),
    ("D", 14.2, 0.010),
];

const STYLES: [(&str, &str); 3] = [
    ("pizza", "Neapolitan-leaning, puffy airy rim, soft centre"),
    ("bianca", "thin and crisp Roman-style, light rise"),
    ("pan", "airy pan pizza, tall open crumb"),
];

fn lerp(lo: f64, hi: f64, u: f64) -> f64 {
    lo + (hi - lo) * u
}

fn round_to(x: f64, step: f64) -> f64 {
    // second rounding strips binary noise such as 0.8500000000000001
    (((x / step).round() * step) * 1e6).round() / 1e6
}

/// Generate an instance deterministically from the split secret.
pub fn generate(
    secret: &SplitSecret,
    split: &str,
    split_size: u32,
    index: u32,
    revision: u32,
) -> Instance {
    let id = instance_id(split, index);
    let stratum = strata::stratum_for(secret, split, split_size, index);
    let mut rng = secret.rng(&seed_label(&id, revision));
    let d = stratum.difficulty.idx();
    let q = &stratum.quantiles;

    // ---- knobs
    let (noise_sigma, spec_error, fridge_drift, budget, n_hidden) = if stratum.ood {
        (
            lerp(2.2, 2.8, q[0]),
            lerp(2.2, 2.8, q[1]),
            lerp(4.5, 6.0, q[2]),
            2,
            7,
        )
    } else {
        let base_noise = [0.5, 1.0, 1.6][d];
        let base_err = [0.5, 1.0, 1.5][d];
        let base_drift = [1.0, 2.0, 3.0][d];
        (
            base_noise * lerp(0.8, 1.2, q[0]),
            base_err * lerp(0.7, 1.3, q[1]),
            base_drift * lerp(0.5, 1.5, q[2]),
            [8, 6, 4][d],
            [2, 4, 6][d],
        )
    };
    let n_products =
        if stratum.family == Family::FullService && stratum.difficulty != Difficulty::Easy {
            2
        } else {
            1
        };
    let knobs = Knobs {
        family: stratum.family,
        difficulty: stratum.difficulty,
        infeasible: stratum.infeasible,
        ood: stratum.ood,
        n_hidden,
        noise_sigma,
        bake_budget: budget,
        spec_error,
        fridge_drift_c: fridge_drift,
        n_products,
        staggered: n_products > 1,
    };

    // ---- which parameters are hidden
    let kinds: Vec<HiddenKind> = family_priority(stratum.family)
        .iter()
        .take(n_hidden as usize)
        .copied()
        .collect();
    let has = |k: HiddenKind| kinds.contains(&k);
    let sign = |rng: &mut ChaCha20Rng| if rng.gen_bool(0.5) { 1.0 } else { -1.0 };

    let yeast_vitality = if has(HiddenKind::YeastVitality) {
        1.0 + sign(&mut rng) * lerp(0.15, 0.4, rng.gen::<f64>()) * spec_error.min(1.5) / 1.5
    } else {
        1.0
    };
    let fridge_offset_c = if has(HiddenKind::FridgeOffset) {
        // fridges drift warm far more often than cold
        let s = if rng.gen_bool(0.8) { 1.0 } else { -0.5 };
        s * fridge_drift
    } else {
        0.0
    };
    let ambient_offset_c = if has(HiddenKind::AmbientOffset) {
        sign(&mut rng) * lerp(1.0, 2.5, rng.gen::<f64>())
    } else {
        0.0
    };
    let oven = OvenState {
        setpoint_offset_c: if has(HiddenKind::OvenOffset) {
            sign(&mut rng) * lerp(15.0, 40.0, rng.gen::<f64>()) * spec_error.min(2.0)
        } else {
            0.0
        },
        top_mult: if has(HiddenKind::OvenTop) {
            1.0 + sign(&mut rng) * lerp(0.12, 0.3, rng.gen::<f64>())
        } else {
            1.0
        },
        bottom_mult: if has(HiddenKind::OvenBottom) {
            1.0 + sign(&mut rng) * lerp(0.12, 0.3, rng.gen::<f64>())
        } else {
            1.0
        },
    };

    let n_lots = if stratum.family == Family::DoughDesign || stratum.family == Family::FullService {
        3
    } else {
        2
    };
    let lot_offset = rng.gen_range(0..=(LOTS.len() - n_lots));
    let mut flours = Vec::new();
    let mut spec_flours = Vec::new();
    for (lot, prot, protease) in LOTS.iter().skip(lot_offset).take(n_lots) {
        let true_prot = if has(HiddenKind::FlourProtein) {
            prot + sign(&mut rng) * lerp(0.6, 1.5, rng.gen::<f64>()) * spec_error.min(2.0)
        } else {
            *prot
        };
        let true_protease = if has(HiddenKind::FlourProtease) {
            protease * lerp(0.5, 5.0, rng.gen::<f64>())
        } else {
            *protease
        };
        flours.push(FlourLotHidden {
            lot: lot.to_string(),
            protein_pct: round_to(true_prot.clamp(8.0, 16.0), 0.01),
            protease_per_hour: true_protease,
        });
        spec_flours.push(SpecFlour {
            lot: lot.to_string(),
            protein_pct: *prot,
            note: match *lot {
                "A" => "all-purpose, house staple".into(),
                "B" => "Italian 00, pizza grade".into(),
                "C" => "strong bread flour, new mill this season".into(),
                _ => "high-gluten, long-ferment grade".into(),
            },
        });
    }

    // ---- products and targets
    let style_pick = rng.gen_range(0..STYLES.len());
    let mut products = Vec::new();
    let mut products_hidden = Vec::new();
    let base_service = match stratum.family {
        Family::ServiceSchedule => round_to(lerp(480.0, 3000.0, q[3]), 15.0) as u32,
        _ => round_to(lerp(1200.0, 2880.0, q[3]), 15.0) as u32,
    };
    for p in 0..n_products as usize {
        let (pid, style) = STYLES[(style_pick + p) % STYLES.len()];
        let service_time = if p == 0 {
            base_service
        } else {
            base_service + round_to(lerp(60.0, 180.0, rng.gen::<f64>()), 15.0) as u32
        };
        let ext_lo = round_to(lerp(0.6, 0.85, rng.gen::<f64>()), 0.01);
        products.push(Product {
            product_id: pid.to_string(),
            style: style.to_string(),
            service_time,
            targets: Targets {
                rise_ratio: round_to(lerp(2.0, 2.6, rng.gen::<f64>()), 0.05),
                extensibility_window: [ext_lo, round_to(ext_lo + 0.3, 0.01)],
                colour_index: round_to(lerp(0.55, 0.75, rng.gen::<f64>()), 0.01),
                bottom_doneness: round_to(lerp(0.6, 0.8, rng.gen::<f64>()), 0.01),
                max_char_index: 0.15,
            },
        });
        let tau_peak = lerp(0.85, 1.2, rng.gen::<f64>());
        products_hidden.push(ProductHidden {
            product_id: pid.to_string(),
            tau_peak,
            tau_target: tau_peak * lerp(0.85, 1.05, rng.gen::<f64>()),
        });
    }

    // ---- constraints
    let salt_lo = round_to(lerp(2.0, 2.6, rng.gen::<f64>()), 0.1);
    let mut constraints = Constraints {
        salt_pct: [salt_lo, round_to(salt_lo + 0.8, 0.1)],
        max_yeast_pct: 1.0,
        allowed_yeast: vec![YeastType::IDY, YeastType::ADY, YeastType::Fresh],
        allowed_flour_lots: flours.iter().map(|f| f.lot.clone()).collect(),
        max_setpoint_c: [500.0, 480.0, 460.0][rng.gen_range(0..3)],
        room_temp_c: [18.0, 30.0],
        retard_temp_c: [1.0, 8.0],
        max_retard_minutes: if stratum.family == Family::ServiceSchedule
            || stratum.family == Family::FullService
        {
            Some(round_to(
                base_service as f64 * lerp(0.55, 0.85, rng.gen::<f64>()),
                15.0,
            ) as u32)
        } else {
            None
        },
        preferment_allowed: stratum.family != Family::OvenTuning,
        min_fermentation_index: if rng.gen_bool(0.4) { Some(0.8) } else { None },
        service_tolerance_min: 15,
    };

    let mut hidden = Hidden {
        kinds,
        yeast_vitality,
        fridge_offset_c,
        ambient_offset_c,
        oven,
        flours,
        products: products_hidden,
    };

    if stratum.infeasible {
        make_infeasible(&mut constraints, &mut products, &mut hidden, &mut rng);
    }

    let spec_sheet = SpecSheet {
        flours: spec_flours,
        yeast_note:
            "Instant dry yeast, new pack, rated 100% vitality. ADY and fresh yeast also in stock."
                .into(),
        fridge_note: "Walk-in fridge holds its setpoint within 0.5 °C (per last service visit)."
            .into(),
        oven_note: format!(
            "Deck oven, max setpoint {:.0} °C. Thermostat calibrated at install.",
            constraints.max_setpoint_c
        ),
        kitchen_note: format!(
            "Proofing cabinet holds {:.0}-{:.0} °C. Fridge accepts {:.0}-{:.0} °C.",
            constraints.room_temp_c[0],
            constraints.room_temp_c[1],
            constraints.retard_temp_c[0],
            constraints.retard_temp_c[1]
        ),
    };

    let service_time = products[0].service_time;
    let mut public = PublicInstance {
        canary: CANARY.into(),
        schema_version: SCHEMA_VERSION.into(),
        instance_id: id,
        split: split.into(),
        family: stratum.family,
        brief_md: String::new(),
        spec_sheet,
        constraints,
        bake_budget: knobs.bake_budget,
        products,
        service_time,
    };
    public.brief_md = brief::render(&public, &mut rng);
    Instance {
        public,
        knobs,
        hidden,
    }
}

/// Make the constraints impossible to satisfy: a short service window, a low
/// yeast cap and no preferment cannot reach the required fermentation index.
fn make_infeasible(
    c: &mut Constraints,
    products: &mut [Product],
    hidden: &mut Hidden,
    rng: &mut ChaCha20Rng,
) {
    let window = round_to(lerp(150.0, 210.0, rng.gen::<f64>()), 15.0) as u32;
    for (i, p) in products.iter_mut().enumerate() {
        p.service_time = window + 60 * i as u32;
    }
    c.max_yeast_pct = round_to(lerp(0.05, 0.1, rng.gen::<f64>()), 0.01);
    c.preferment_allowed = false;
    c.max_retard_minutes = None;
    // Largest possible progress: strongest yeast at the cap, every minute at the
    // warmest room temperature. Lower the yeast cap until the requirement that
    // rules this out stays modest (<= 1.2), so the brief does not give it away.
    let mut worst = 1.5f64;
    for _ in 0..20 {
        let rate = physics::yeast_rate(
            YeastType::IDY,
            c.max_yeast_pct,
            c.salt_pct[0],
            hidden.yeast_vitality * 1.15,
        );
        let mut need_max = 0.0f64;
        worst = 1.5;
        for (p, ph) in products.iter().zip(hidden.products.iter()) {
            let warm = c.room_temp_c[1] + hidden.ambient_offset_c.max(0.0) + 1.5;
            let segs = [physics::Segment {
                minutes: p.service_time + c.service_tolerance_min,
                ambient_c: warm,
            }];
            let fi_max = physics::fermentation_index(
                physics::ferment(&segs, rate, warm, 0.0).tau_end(),
                ph.tau_target,
            );
            worst = worst.min(1.5 - fi_max);
            need_max = need_max.max(round_to((fi_max / 0.75).max(0.85), 0.05));
        }
        c.min_fermentation_index = Some(need_max);
        if need_max <= 1.2 || c.max_yeast_pct <= 0.01 {
            break;
        }
        c.max_yeast_pct = round_to((c.max_yeast_pct * 0.7).max(0.01), 0.01);
    }
    debug_assert!(worst > 0.0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deterministic() {
        let s = SplitSecret::dev();
        let a = generate(&s, "dev", 50, 3, 0);
        let b = generate(&s, "dev", 50, 3, 0);
        assert_eq!(a, b);
        let c = generate(&s, "dev", 50, 3, 1);
        assert_ne!(a.hidden, c.hidden);
    }

    #[test]
    fn different_secret_different_hidden() {
        let a = generate(&SplitSecret::dev(), "x", 50, 1, 0);
        let b = generate(
            &SplitSecret::new(b"another-secret-of-length".to_vec()),
            "x",
            50,
            1,
            0,
        );
        assert_ne!(a.hidden, b.hidden);
    }

    #[test]
    fn public_json_has_no_hidden_fields() {
        let inst = generate(&SplitSecret::dev(), "dev", 50, 7, 0);
        let js = serde_json::to_string(&inst.public).unwrap();
        for bad in [
            "tau_peak",
            "tau_target",
            "yeast_vitality",
            "fridge_offset",
            "infeasible",
            "protease",
            "difficulty",
            "noise_sigma",
            "ood",
        ] {
            assert!(
                !js.contains(&format!("\"{bad}\":")),
                "public instance leaks {bad}"
            );
        }
        assert!(js.contains(CANARY));
    }

    #[test]
    fn secret_debug_is_redacted() {
        let s = SplitSecret::new(b"super-secret-value-123".to_vec());
        assert!(!format!("{s:?}").contains("super"));
    }
}
