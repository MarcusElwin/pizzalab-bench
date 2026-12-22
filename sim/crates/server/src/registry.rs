//! Split registry: manifests plus secrets, with an instance cache.

use anyhow::{bail, Context, Result};
use instance::{Instance, ManifestEntry, SplitSecret};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Manifest {
    pub canary: String,
    pub split: String,
    pub n: u32,
    /// Instances per stratified batch. Absent when the split is a single batch.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub batch: Option<u32>,
    pub instances: Vec<ManifestEntry>,
}

impl Manifest {
    pub fn load(path: &Path) -> Result<Self> {
        let txt =
            std::fs::read_to_string(path).with_context(|| format!("reading {}", path.display()))?;
        Ok(serde_json::from_str(&txt)?)
    }
}

pub struct Split {
    pub manifest: Manifest,
    pub secret: SplitSecret,
}

#[derive(Clone, Default)]
pub struct Registry {
    splits: Arc<HashMap<String, Split>>,
    cache: Arc<Mutex<HashMap<String, Arc<Instance>>>>,
}

impl Registry {
    pub fn new(splits: Vec<Split>) -> Self {
        let map = splits
            .into_iter()
            .map(|s| (s.manifest.split.clone(), s))
            .collect();
        Self {
            splits: Arc::new(map),
            cache: Default::default(),
        }
    }

    /// Parse `NAME=MANIFEST[:SECRET_FILE]`. The dev split may omit the secret.
    pub fn parse_spec(spec: &str) -> Result<Split> {
        let (name, rest) = spec
            .split_once('=')
            .context("split spec must be NAME=MANIFEST[:SECRET_FILE]")?;
        let (manifest_path, secret_path) = match rest.split_once(':') {
            Some((m, s)) => (m, Some(s)),
            None => (rest, None),
        };
        let manifest = Manifest::load(Path::new(manifest_path))?;
        if manifest.split != name {
            bail!(
                "manifest {} is for split {}, not {}",
                manifest_path,
                manifest.split,
                name
            );
        }
        let secret = match secret_path {
            Some(p) => SplitSecret::from_file(Path::new(p))
                .with_context(|| format!("reading secret for split {name}"))?,
            None if name == "dev" => SplitSecret::dev(),
            None => bail!("split {name} needs a secret file"),
        };
        Ok(Split { manifest, secret })
    }

    pub fn split_of(id: &str) -> Option<&str> {
        id.rsplit_once('-').map(|(s, _)| s)
    }

    pub fn secret(&self, id: &str) -> Option<&SplitSecret> {
        self.splits.get(Self::split_of(id)?).map(|s| &s.secret)
    }

    pub fn instance(&self, id: &str) -> Option<Arc<Instance>> {
        if let Some(i) = self.cache.lock().unwrap().get(id) {
            return Some(i.clone());
        }
        let split = self.splits.get(Self::split_of(id)?)?;
        let entry = split
            .manifest
            .instances
            .iter()
            .find(|e| e.instance_id == id)?;
        let inst = Arc::new(instance::generate(
            &split.secret,
            &split.manifest.split,
            split.manifest.batch.unwrap_or(split.manifest.n),
            entry.index,
            entry.revision,
        ));
        self.cache
            .lock()
            .unwrap()
            .insert(id.to_string(), inst.clone());
        Some(inst)
    }
}
