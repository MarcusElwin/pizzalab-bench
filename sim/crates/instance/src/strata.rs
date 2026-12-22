//! Stratified assignment of instances to (family x difficulty x infeasible).
//!
//! The canonical list of strata cycles through the same cells for every split, so
//! `dev` (the public set) and `private-holdout` have the same proportions. A
//! secret-keyed permutation maps instance indices onto that list, so the
//! public instance id does not reveal its stratum.
//!
//! A split can grow in batches: indices `n..2n` get the same strata again under
//! a new permutation, so earlier instances never change.

use crate::{Difficulty, Family, SplitSecret};
use rand::seq::SliceRandom;
use serde::{Deserialize, Serialize};

pub const INFEASIBLE_FRACTION: f64 = 0.08;
pub const OOD_EVERY: usize = 5; // 20% of feasible hold-out instances
pub const OOD_SPLIT: &str = "private-holdout";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Stratum {
    pub family: Family,
    pub difficulty: Difficulty,
    pub infeasible: bool,
    pub ood: bool,
    /// Low-discrepancy positions in [0, 1) for the continuous knobs.
    pub quantiles: [f64; 4],
}

const PHI: f64 = 0.618_033_988_749_895;

fn quantiles(k: usize, n: usize) -> [f64; 4] {
    let base = (k as f64 + 0.5) / n.max(1) as f64;
    let mut q = [0.0; 4];
    for (j, slot) in q.iter_mut().enumerate() {
        *slot = (base + j as f64 * PHI).fract();
    }
    q
}

/// The canonical, unpermuted stratum list for a split.
pub fn canonical(split: &str, n: u32) -> Vec<Stratum> {
    let n = n as usize;
    let n_inf = ((n as f64) * INFEASIBLE_FRACTION).round() as usize;
    let n_feas = n - n_inf;
    let cells: Vec<(Family, Difficulty)> = Family::ALL
        .iter()
        .flat_map(|f| Difficulty::ALL.iter().map(move |d| (*f, *d)))
        .collect();
    // How many members each cell gets, and member positions.
    let mut cell_sizes = vec![0usize; cells.len()];
    for i in 0..n_feas {
        cell_sizes[i % cells.len()] += 1;
    }
    let mut cell_seen = vec![0usize; cells.len()];
    let mut out = Vec::with_capacity(n);
    for i in 0..n_feas {
        let c = i % cells.len();
        let k = cell_seen[c];
        cell_seen[c] += 1;
        let (family, difficulty) = cells[c];
        let ood = split == OOD_SPLIT && i % OOD_EVERY == OOD_EVERY - 1;
        out.push(Stratum {
            family,
            difficulty,
            infeasible: false,
            ood,
            quantiles: quantiles(k, cell_sizes[c]),
        });
    }
    for i in 0..n_inf {
        out.push(Stratum {
            family: Family::ALL[i % 4],
            difficulty: Difficulty::Medium,
            infeasible: true,
            ood: false,
            quantiles: quantiles(i, n_inf),
        });
    }
    out
}

/// Secret-keyed permutation of `0..n` for one batch.
pub fn permutation(secret: &SplitSecret, split: &str, n: u32, batch: u32) -> Vec<usize> {
    let mut idx: Vec<usize> = (0..n as usize).collect();
    let label = match batch {
        0 => format!("perm|{split}|{n}"),
        b => format!("perm|{split}|{n}|batch{b}"),
    };
    let mut rng = secret.rng(&label);
    idx.shuffle(&mut rng);
    idx
}

pub fn stratum_for(secret: &SplitSecret, split: &str, n: u32, index: u32) -> Stratum {
    let list = canonical(split, n);
    let (batch, i) = (index / n.max(1), (index % n.max(1)) as usize);
    let c = permutation(secret, split, n, batch)[i];
    let mut s = list[c].clone();
    if batch > 0 {
        // Land between the earlier batches' positions instead of repeating them.
        let same = |x: &&Stratum| {
            (x.family, x.difficulty, x.infeasible) == (s.family, s.difficulty, s.infeasible)
        };
        let cell = list.iter().filter(same).count().max(1) as f64;
        let shift = (batch as f64 * PHI).fract() / cell;
        s.quantiles = s.quantiles.map(|q| (q + shift).fract());
    }
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn infeasible_share_is_about_eight_percent() {
        for (split, n) in [("dev", 50u32), ("private-holdout", 100)] {
            let l = canonical(split, n);
            let inf = l.iter().filter(|s| s.infeasible).count();
            assert!(
                (inf as f64 / n as f64 - 0.08).abs() < 0.01,
                "{split}: {inf}"
            );
        }
    }

    #[test]
    fn public_and_private_have_same_proportions() {
        let a = canonical("dev", 50);
        let b = canonical(OOD_SPLIT, 100);
        let share = |l: &[Stratum], s: &Stratum| {
            let same = |x: &&Stratum| {
                (x.family, x.difficulty, x.infeasible) == (s.family, s.difficulty, s.infeasible)
            };
            l.iter().filter(same).count() as f64 / l.len() as f64
        };
        for s in a.iter().chain(&b) {
            assert!((share(&a, s) - share(&b, s)).abs() < 0.02, "{s:?}");
        }
        let ood = b.iter().filter(|s| s.ood).count();
        assert!((17..=20).contains(&ood), "ood = {ood}");
    }

    #[test]
    fn a_second_batch_repeats_the_strata_at_new_positions() {
        let s = SplitSecret::dev();
        let key = |x: &Stratum| (x.family, x.difficulty, x.infeasible);
        let batch = |r: std::ops::Range<u32>| -> Vec<Stratum> {
            r.map(|i| stratum_for(&s, "dev", 50, i)).collect()
        };
        let (a, b) = (batch(0..50), batch(50..100));
        for x in &a {
            let count = |l: &[Stratum]| l.iter().filter(|y| key(y) == key(x)).count();
            assert_eq!(count(&a), count(&b));
            assert!(b
                .iter()
                .all(|y| y.quantiles[0] != x.quantiles[0] || key(y) != key(x)));
        }
        assert!(a.iter().zip(&b).any(|(x, y)| key(x) != key(y)));
    }
}
