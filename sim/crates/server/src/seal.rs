//! Sealed reference files: oracle and spec-sheet plans encrypted with the split
//! secret, so they can live in git and in the grader image without revealing
//! anything to someone who does not hold the secret.
//!
//! One JSON object per line: `{"instance_id", "nonce", "sealed"}`. The key is
//! HMAC(secret, "reference-seal|v1"), the cipher ChaCha20-Poly1305 with a random
//! 96-bit nonce, and the instance id is authenticated as associated data.

use crate::grader::{OracleEntry, References};
use anyhow::{anyhow, bail, Context, Result};
use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{ChaCha20Poly1305, Nonce};
use instance::SplitSecret;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SealedLine {
    instance_id: String,
    nonce: String,
    sealed: String,
}

fn cipher(secret: &SplitSecret) -> ChaCha20Poly1305 {
    ChaCha20Poly1305::new(&secret.hmac("reference-seal|v1").into())
}

/// Seal every line of an `oracle.jsonl` file.
pub fn seal(secret: &SplitSecret, plain: &str) -> Result<String> {
    let c = cipher(secret);
    let mut out = String::new();
    for (i, line) in plain.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let e: OracleEntry =
            serde_json::from_str(line).with_context(|| format!("oracle line {}", i + 1))?;
        let mut nonce = [0u8; 12];
        rand::rngs::OsRng.fill_bytes(&mut nonce);
        let ct = c
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: line.trim().as_bytes(),
                    aad: e.instance_id.as_bytes(),
                },
            )
            .map_err(|_| anyhow!("sealing failed"))?;
        out += &serde_json::to_string(&SealedLine {
            instance_id: e.instance_id,
            nonce: hex::encode(nonce),
            sealed: hex::encode(ct),
        })?;
        out.push('\n');
    }
    Ok(out)
}

/// Decrypt a sealed file back to `oracle.jsonl` text. Fails on a wrong secret
/// or on any altered line.
pub fn open(secret: &SplitSecret, sealed: &str) -> Result<String> {
    let c = cipher(secret);
    let mut out = String::new();
    for line in sealed.lines().filter(|l| !l.trim().is_empty()) {
        let s: SealedLine = serde_json::from_str(line).context("sealed line")?;
        let nonce = hex::decode(&s.nonce)?;
        if nonce.len() != 12 {
            bail!("bad nonce for {}", s.instance_id);
        }
        let pt = c
            .decrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &hex::decode(&s.sealed)?,
                    aad: s.instance_id.as_bytes(),
                },
            )
            .map_err(|_| {
                anyhow!(
                    "cannot open {}: wrong secret or altered file",
                    s.instance_id
                )
            })?;
        out += std::str::from_utf8(&pt)?;
        out.push('\n');
    }
    Ok(out)
}

/// References from a sealed file.
pub fn load_sealed(secret: &SplitSecret, sealed: &str) -> Result<HashMap<String, References>> {
    crate::grader::parse_oracles(&open(secret, sealed)?)
}
