//! Stratified assignment of instances to (family x difficulty x infeasible).
//!
//! The canonical list of strata is the same for every split of a given size, so
//! `public-test` and `private-holdout` are stratified identically. A
//! secret-keyed permutation maps instance indices onto that list, so the
//! public instance id does not reveal its stratum.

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

/// Secret-keyed permutation of `0..n`.
pub fn permutation(secret: &SplitSecret, split: &str, n: u32) -> Vec<usize> {
    let mut idx: Vec<usize> = (0..n as usize).collect();
    let mut rng = secret.rng(&format!("perm|{split}|{n}"));
    idx.shuffle(&mut rng);
    idx
}

pub fn stratum_for(secret: &SplitSecret, split: &str, n: u32, index: u32) -> Stratum {
    let list = canonical(split, n);
    let perm = permutation(secret, split, n);
    let i = (index as usize) % list.len().max(1);
    list[perm[i]].clone()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn infeasible_share_is_about_eight_percent() {
        for (split, n) in [
            ("dev", 50u32),
            ("public-test", 150),
            ("private-holdout", 150),
        ] {
            let l = canonical(split, n);
            let inf = l.iter().filter(|s| s.infeasible).count();
            assert!(
                (inf as f64 / n as f64 - 0.08).abs() < 0.01,
                "{split}: {inf}"
            );
        }
    }

    #[test]
    fn public_and_private_have_same_strata() {
        let a = canonical("public-test", 150);
        let b = canonical(OOD_SPLIT, 150);
        for (x, y) in a.iter().zip(b.iter()) {
            assert_eq!(
                (x.family, x.difficulty, x.infeasible),
                (y.family, y.difficulty, y.infeasible)
            );
        }
        let ood = b.iter().filter(|s| s.ood).count();
        assert!((25..=32).contains(&ood), "ood = {ood}");
    }
}
