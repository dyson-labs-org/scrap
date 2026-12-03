use anyhow::{ensure, Context, Result};
use rand::{rngs::OsRng, RngCore};
use scrap_core::{derive_public_key, KeySigner};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};
use zeroize::Zeroizing;

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OperatorConfig {
    pub operator_id: String,
    pub audience: String,
    pub norad_id: u32,
    pub executor_pubkey: String,
    pub signing_key_file: PathBuf,
    pub database: PathBuf,
    pub client_id: String,
    pub client_secret_file: PathBuf,
    pub subject: String,
    pub subject_pubkey: String,
    /// When true, an operator-owned approval record is required before issuance.
    pub require_approval_record: bool,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutorConfig {
    pub operator_id: String,
    pub audience: String,
    pub operator_pubkey: String,
    pub signing_key_file: PathBuf,
    pub database: PathBuf,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClientConfig {
    pub client_id: String,
    pub client_secret_file: PathBuf,
    pub subject: String,
    pub subject_pubkey: String,
    pub audience: String,
    pub signing_key_file: PathBuf,
    pub operator_pubkey: String,
    pub executor_pubkey: String,
}

pub fn read_config<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    serde_json::from_slice(&fs::read(path).context("read configuration")?)
        .context("parse configuration")
}

pub fn read_secret(path: &Path) -> Result<Zeroizing<String>> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        ensure!(
            fs::metadata(path)?.permissions().mode() & 0o077 == 0,
            "secret file must be owner-only"
        );
    }
    let contents = Zeroizing::new(fs::read_to_string(path).context("read secret file")?);
    Ok(Zeroizing::new(contents.trim().to_owned()))
}

pub fn read_key(path: &Path) -> Result<Zeroizing<Vec<u8>>> {
    let text = read_secret(path)?;
    let bytes = Zeroizing::new(hex::decode(text.as_str()).context("private key must be hex")?);
    KeySigner::from_slice(&bytes).context("invalid private key")?;
    Ok(bytes)
}

pub fn write_private(path: &Path, bytes: &[u8]) -> Result<()> {
    let parent = path.parent().context("file requires a parent directory")?;
    let mut file = tempfile::NamedTempFile::new_in(parent)?;
    file.write_all(bytes)?;
    file.as_file().sync_all()?;
    // Publish complete contents atomically, and never overwrite another task or key.
    file.persist_noclobber(path)
        .context("create a new private file")?;
    #[cfg(unix)]
    {
        fs::File::open(parent)?.sync_all()?;
    }
    Ok(())
}

/// Generate three independent identities, with no shared signing secrets.
pub fn init(directory: &Path) -> Result<()> {
    ensure!(
        !directory.exists(),
        "choose a new directory for the example identities"
    );
    fs::create_dir_all(directory)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(directory, fs::Permissions::from_mode(0o700))?;
    }
    let directory = directory.canonicalize()?;
    let mut public = Vec::new();
    for name in ["operator", "executor", "client"] {
        let mut key = Zeroizing::new([0u8; 32]);
        OsRng.fill_bytes(&mut *key);
        public.push(hex::encode(derive_public_key(&*key)?));
        let encoded = Zeroizing::new(hex::encode(key.as_slice()));
        write_private(&directory.join(format!("{name}.key")), encoded.as_bytes())?;
    }
    write_private(
        &directory.join("client.secret"),
        crate::random_id().as_bytes(),
    )?;
    let operator = OperatorConfig {
        operator_id: "EXAMPLE-OPERATOR".into(),
        audience: "EXAMPLE-SATELLITE-99999".into(),
        norad_id: 99999,
        executor_pubkey: public[1].clone(),
        signing_key_file: directory.join("operator.key"),
        database: directory.join("operator.db"),
        client_id: "example-customer".into(),
        client_secret_file: directory.join("client.secret"),
        subject: "EXAMPLE-CUSTOMER".into(),
        subject_pubkey: public[2].clone(),
        require_approval_record: false,
    };
    let executor = ExecutorConfig {
        operator_id: operator.operator_id.clone(),
        audience: operator.audience.clone(),
        operator_pubkey: public[0].clone(),
        signing_key_file: directory.join("executor.key"),
        database: directory.join("executor.db"),
    };
    let client = ClientConfig {
        client_id: operator.client_id.clone(),
        client_secret_file: operator.client_secret_file.clone(),
        subject: operator.subject.clone(),
        subject_pubkey: public[2].clone(),
        audience: operator.audience.clone(),
        signing_key_file: directory.join("client.key"),
        operator_pubkey: public[0].clone(),
        executor_pubkey: public[1].clone(),
    };
    write_private(
        &directory.join("operator.json"),
        &serde_json::to_vec_pretty(&operator)?,
    )?;
    write_private(
        &directory.join("executor.json"),
        &serde_json::to_vec_pretty(&executor)?,
    )?;
    write_private(
        &directory.join("client.json"),
        &serde_json::to_vec_pretty(&client)?,
    )?;
    Ok(())
}
