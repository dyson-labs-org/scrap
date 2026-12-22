//! See README.md for the operator walkthrough.
mod pilot;

use std::path::PathBuf;

fn main() -> pilot::Result<()> {
    let path = PathBuf::from(
        std::env::args_os()
            .nth(1)
            .ok_or("supply a fresh output directory")?,
    );
    let trace = pilot::run(&path)?;
    println!("DELTA-07 / revision 2   |   offline synthetic processing");
    println!("source.bmp 256x192  ->  box-v1  ->  B/preview.bmp 64x48");
    println!("A dispatched. Return interrupted. Outcome unknown.");
    for event in trace["execution_only"]["journal"]["events"]
        .as_array()
        .unwrap()
    {
        if let Some(reason) = event["denied"].as_str() {
            println!(
                "B held: {reason} ({} transfers, {} starts)",
                event["transfers"], event["dispatches"]
            );
        }
    }
    println!(
        "B authorized: fenced A, repeatable task, one retry, owner release and provider approval."
    );
    println!("B receipt verified and bytes acknowledged. Simulated buyer accepted B.");
    println!("After restart: A receipt verified, late result saved, replay ignored.\n");
    println!("Run             Attempts  Accepted  Replays   Simulated s    Measured us");
    println!("                                              accept/recover  accept/recover");
    for (name, key) in [("Local schedule", "baseline"), ("SCRAP", "execution_only")] {
        let row = &trace[key];
        let sim = &row["simulated_seconds"];
        let wall = &row["elapsed_us"];
        println!(
            "{name:<16}{}         {}         {}         {}/{}           {}/{}",
            row["processing_attempts"],
            row["accepted_count"],
            row["duplicate_returns"],
            sim["to_accept"],
            sim["to_recover"],
            wall["to_accept"],
            wall["to_recover"]
        );
    }
    println!(
        "Local checks in both runs. SCRAP also verifies signed authority and executor assertions."
    );
    println!("Zero payment actions and settlement effects. No mission or spacecraft authority.");
    println!("Open {} and trace.json", path.join("index.html").display());
    Ok(())
}
