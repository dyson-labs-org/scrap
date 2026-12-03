use crate::{
    config::{read_key, read_secret, write_private, ClientConfig},
    executor::{make_task, strict_token, task_message, verify_result, Completed, Task},
    now,
    operator::{TokenConstraints, TokenRequest},
    random_id, timestamp, unbase64, CAPABILITY, MAX_BODY, MAX_INPUT,
};
use anyhow::{ensure, Context, Result};
use reqwest::{Client, Response, Url};
use scrap_core::{
    decode_task_request, derive_public_key, sha256, verify_signature, KeySigner, TokenValidator,
};
use serde_json::Value;
use std::{fs, io::Read, path::Path, time::Duration};

pub fn prepare(config: &ClientConfig, input_file: &Path, directory: &Path) -> Result<()> {
    ensure!(!directory.exists(), "choose a new task directory");
    let mut input = Vec::new();
    fs::File::open(input_file)?
        .take((MAX_INPUT + 1) as u64)
        .read_to_end(&mut input)?;
    ensure!(input.len() <= MAX_INPUT, "input must be at most 64 KiB");
    let key = read_key(&config.signing_key_file)?;
    let request = TokenRequest {
        subject: config.subject.clone(),
        subject_pubkey: hex::encode(derive_public_key(&key)?),
        audience: config.audience.clone(),
        capabilities: vec![CAPABILITY.into()],
        constraints: TokenConstraints {
            valid_from: None,
            valid_until: timestamp(now() + 900),
            max_tasks: Some(1),
        },
        payment: None,
        delegation: None,
    };
    fs::create_dir_all(directory)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(directory, fs::Permissions::from_mode(0o700))?;
    }
    write_private(
        &directory.join("request.json"),
        &serde_json::to_vec_pretty(&request)?,
    )?;
    write_private(&directory.join("input.bin"), &input)?;
    write_private(&directory.join("idempotency.key"), random_id().as_bytes())?;
    Ok(())
}

fn endpoint(origin: &str, path: &str) -> Result<Url> {
    let mut url = Url::parse(origin)?;
    ensure!(
        url.username().is_empty()
            && url.password().is_none()
            && url.query().is_none()
            && url.fragment().is_none(),
        "use a plain API origin"
    );
    ensure!(url.path() == "/", "API origin must have no path prefix");
    let loopback = url.host_str().is_some_and(|host| {
        host == "localhost"
            || host
                .parse::<std::net::IpAddr>()
                .is_ok_and(|ip| ip.is_loopback())
    });
    ensure!(
        url.scheme() == "https" || (url.scheme() == "http" && loopback),
        "use HTTPS or loopback HTTP"
    );
    url.set_path(path);
    Ok(url)
}

async fn response_json(mut response: Response) -> Result<Value> {
    let status = response.status();
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await? {
        ensure!(bytes.len() + chunk.len() <= MAX_BODY, "response too large");
        bytes.extend_from_slice(&chunk);
    }
    let value: Value = serde_json::from_slice(&bytes).context("expected JSON response")?;
    if !status.is_success() {
        // Print only the bounded error code, never credentials or token artifacts.
        let code = value
            .pointer("/error/code")
            .and_then(Value::as_str)
            .unwrap_or("request_failed");
        anyhow::bail!(
            "HTTP {} ({})",
            status.as_u16(),
            code.chars().take(80).collect::<String>()
        );
    }
    Ok(value)
}

fn checked_token(config: &ClientConfig, token_bytes: &[u8], current: Option<u64>) -> Result<()> {
    let token = strict_token(token_bytes)?;
    let issuer = hex::decode(&config.operator_pubkey)?;
    let mut validator = TokenValidator::new(&token).with_issuer_key(&issuer);
    if let Some(current) = current {
        validator = validator.at_time(current);
        ensure!(current < token.payload.exp, "token expired");
    }
    validator.validate()?;
    ensure!(
        token.header.typ == "SAT-CAP" && token.payload.prf.is_none(),
        "delegation unsupported"
    );
    ensure!(
        token.payload.aud == config.audience
            && token.payload.sub == config.subject
            && token.payload.cap == [CAPABILITY],
        "token does not match requested service"
    );
    ensure!(
        token.payload.cmd_pub == Some(hex::decode(&config.subject_pubkey)?),
        "token is bound to a different requester"
    );
    Ok(())
}

fn checked_task(config: &ClientConfig, task: &Task, current: Option<u64>) -> Result<()> {
    let request_bytes = unbase64(&task.request, 16 * 1024)?;
    let request = decode_task_request(&request_bytes)?;
    checked_token(config, &request.capability_token, current)?;
    let token = strict_token(&request.capability_token)?;
    let key = token.payload.cmd_pub.context("missing customer key")?;
    let binding = [
        token.payload.jti.as_bytes(),
        request.payment_hash.as_slice(),
    ]
    .concat();
    ensure!(
        verify_signature(&key, &binding, &request.binding_sig)?,
        "invalid customer binding signature"
    );
    let message = task_message(
        &request_bytes,
        &task.capability,
        &unbase64(&task.input, MAX_INPUT)?,
    )?;
    ensure!(
        verify_signature(&key, &message, &unbase64(&task.signature, 80)?)?,
        "invalid customer task signature"
    );
    Ok(())
}

/// Reuses a saved signed task after a lost response, including with the operator
/// offline. All protocol artifacts remain in the task directory for inspection.
pub async fn run(
    config: &ClientConfig,
    directory: &Path,
    operator_url: &str,
    executor_url: &str,
) -> Result<()> {
    let client = Client::builder()
        .timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none())
        .build()?;
    let input = fs::read(directory.join("input.bin"))?;
    ensure!(input.len() <= MAX_INPUT, "input too large");
    let task_path = directory.join("task.json");
    let task: Task;
    if task_path.exists() {
        task = serde_json::from_slice(&fs::read(&task_path)?)?;
        ensure!(
            unbase64(&task.input, MAX_INPUT).map_err(|e| anyhow::anyhow!("{}", e.1))? == input,
            "saved task differs from input"
        );
    } else {
        let request: TokenRequest =
            serde_json::from_slice(&fs::read(directory.join("request.json"))?)?;
        let secret = read_secret(&config.client_secret_file)?;
        let oauth = response_json(
            client
                .post(endpoint(operator_url, "/oauth/token")?)
                .form(&[
                    ("grant_type", "client_credentials"),
                    ("client_id", config.client_id.as_str()),
                    ("client_secret", secret.as_str()),
                ])
                .send()
                .await?,
        )
        .await?;
        let bearer = oauth["access_token"]
            .as_str()
            .context("missing access token")?;
        let metadata = response_json(
            client
                .get(endpoint(operator_url, "/operator")?)
                .bearer_auth(bearer)
                .send()
                .await?,
        )
        .await?;
        ensure!(
            metadata["signing_pubkey"].as_str() == Some(config.operator_pubkey.as_str()),
            "operator key differs from pinned trust root"
        );
        let catalogue = response_json(
            client
                .get(endpoint(operator_url, "/satellites")?)
                .bearer_auth(bearer)
                .send()
                .await?,
        )
        .await?;
        ensure!(
            catalogue["satellites"]
                .as_array()
                .context("missing satellite catalogue")?
                .iter()
                .any(|sat| sat["name"].as_str() == Some(config.audience.as_str())
                    && sat["identity_pubkey"].as_str() == Some(config.executor_pubkey.as_str())),
            "target identity differs from pinned executor"
        );
        let response = response_json(
            client
                .post(endpoint(operator_url, "/tokens")?)
                .bearer_auth(bearer)
                .header(
                    "Idempotency-Key",
                    fs::read_to_string(directory.join("idempotency.key"))?,
                )
                .json(&request)
                .send()
                .await?,
        )
        .await?;
        let token = unbase64(
            response["token"].as_str().context("missing token")?,
            16 * 1024,
        )
        .map_err(|e| anyhow::anyhow!("{}", e.1))?;
        checked_token(config, &token, Some(now()))?;
        let signer = KeySigner::from_slice(&read_key(&config.signing_key_file)?)?;
        task = make_task(&token, &input, CAPABILITY, &signer)
            .map_err(|e| anyhow::anyhow!("{}", e.1))?;
        write_private(&task_path, &serde_json::to_vec_pretty(&task)?)?;
    }
    checked_task(config, &task, Some(now()))?;
    let response = response_json(
        client
            .post(endpoint(executor_url, "/tasks")?)
            .json(&task)
            .send()
            .await?,
    )
    .await?;
    let completed: Completed = serde_json::from_value(response)?;
    let output = verify_result(&task, &completed, &hex::decode(&config.executor_pubkey)?)
        .map_err(|e| anyhow::anyhow!("{}", e.1))?;
    ensure!(
        output == sha256(&input),
        "service output differs from the expected digest"
    );
    save_result(
        &directory.join("receipt.json"),
        &serde_json::to_vec_pretty(&completed)?,
    )?;
    save_result(&directory.join("output.bin"), &output)?;
    println!(
        "Verified task {}\nSHA-256 {}",
        completed.task_jti,
        hex::encode(output)
    );
    Ok(())
}

fn save_result(path: &Path, bytes: &[u8]) -> Result<()> {
    if path.exists() {
        ensure!(
            fs::read(path)? == bytes,
            "saved result differs from returned result"
        );
    } else {
        write_private(path, bytes)?;
    }
    Ok(())
}

pub fn verify(config: &ClientConfig, directory: &Path) -> Result<()> {
    let task = serde_json::from_slice(&fs::read(directory.join("task.json"))?)?;
    checked_task(config, &task, None)?;
    let completed = serde_json::from_slice(&fs::read(directory.join("receipt.json"))?)?;
    let output = verify_result(&task, &completed, &hex::decode(&config.executor_pubkey)?)
        .map_err(|e| anyhow::anyhow!("{}", e.1))?;
    ensure!(
        output == fs::read(directory.join("output.bin"))?,
        "output file differs from receipt"
    );
    ensure!(
        output == sha256(&fs::read(directory.join("input.bin"))?),
        "output does not match input digest"
    );
    println!("Verified saved receipt and output");
    Ok(())
}
