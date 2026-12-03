use anyhow::Result;
use clap::{Parser, Subcommand};
use scrap_reference::{
    client,
    config::{self, read_config},
    executor::{self, Executor, ShaDigest},
    operator::{self, Operator},
    transport,
};
use std::{net::SocketAddr, path::PathBuf, sync::Arc};

#[derive(Parser)]
#[command(about = "SCRAP Operator API and executor reference", version)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Generate independent operator, executor and customer identities.
    Init { directory: PathBuf },
    /// Serve the ground-side Operator API.
    Operator {
        #[arg(long)]
        config: PathBuf,
        #[arg(long, default_value = "127.0.0.1:8080")]
        bind: SocketAddr,
    },
    /// Serve an executor with the SHA-256 example handler.
    Executor {
        #[arg(long)]
        config: PathBuf,
        #[arg(long, default_value = "127.0.0.1:8081")]
        bind: SocketAddr,
    },
    /// Prepare a customer request and input for inspection before submission.
    Prepare {
        #[arg(long)]
        config: PathBuf,
        #[arg(long)]
        input: PathBuf,
        #[arg(long)]
        directory: PathBuf,
    },
    /// Authorize, execute and verify a prepared task. Reuses saved tasks on retry.
    Run {
        #[arg(long)]
        config: PathBuf,
        #[arg(long)]
        directory: PathBuf,
        #[arg(long, default_value = "http://127.0.0.1:8080")]
        operator_url: String,
        #[arg(long, default_value = "http://127.0.0.1:8081")]
        executor_url: String,
    },
    /// Record an operator approval for this exact customer's token request.
    Approve {
        #[arg(long)]
        config: PathBuf,
        #[arg(long)]
        directory: PathBuf,
    },
    /// Independently check the saved receipt and output, with both services offline.
    Verify {
        #[arg(long)]
        config: PathBuf,
        #[arg(long)]
        directory: PathBuf,
    },
}

#[tokio::main]
async fn main() -> Result<()> {
    match Cli::parse().command {
        Command::Init { directory } => {
            config::init(&directory)?;
            println!("Created identities in {}", directory.display());
        }
        Command::Operator { config, bind } => {
            transport::serve(
                operator::router(Arc::new(Operator::open(read_config(&config)?)?)),
                bind,
            )
            .await?
        }
        Command::Executor { config, bind } => {
            transport::serve(
                executor::router(Arc::new(Executor::open(
                    read_config(&config)?,
                    Arc::new(ShaDigest),
                )?)),
                bind,
            )
            .await?
        }
        Command::Prepare {
            config,
            input,
            directory,
        } => client::prepare(&read_config(&config)?, &input, &directory)?,
        Command::Run {
            config,
            directory,
            operator_url,
            executor_url,
        } => {
            client::run(
                &read_config(&config)?,
                &directory,
                &operator_url,
                &executor_url,
            )
            .await?
        }
        Command::Approve { config, directory } => {
            let operator = Operator::open(read_config(&config)?)?;
            let digest = operator
                .approve(
                    &read_config(&directory.join("request.json"))?,
                    &std::fs::read_to_string(directory.join("idempotency.key"))?,
                )
                .map_err(|e| anyhow::anyhow!("{}", e.1))?;
            println!("Approved request {digest}");
        }
        Command::Verify { config, directory } => {
            client::verify(&read_config(&config)?, &directory)?
        }
    }
    Ok(())
}
