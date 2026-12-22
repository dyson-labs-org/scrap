# SCRAP Message Schemas

CDDL (Concise Data Definition Language, RFC 8610) schemas for SCRAP protocol messages.

## Files

| File | Description |
|------|-------------|
| `scrap.cddl` | Complete CDDL schema for all message types |
| `validate_examples.py` | Generate and validate CBOR examples |
| `examples/` | Generated CBOR test messages |

## Message Types

### Core Protocol

| Type | Description | Schema Reference |
|------|-------------|------------------|
| `capability-token` | Authorization token for task execution | §2 |
| `bound-task-request` | Task + payment binding | §3 |
| `execution-proof` | Proof of completed task | §4 |
| `dispute-message` | Customer dispute with evidence | §5 |
| `task-response` | Accepted/Rejected/Completed/Failed | §6 |

### Transport

| Type | Description |
|------|-------------|
| `isl-scrap-message` | ISL encapsulation wrapper |
| `lightning-wrapper` | BOLT message encapsulation |
| `heartbeat` | Keepalive with channel state |

### Settlement Extensions

| Type | Description | Schema Reference |
|------|-------------|------------------|
| `fee-bearing-settlement-record` | Optional signed fee terms for recognized transactions; not part of the core ISL payload union unless a future profile adopts it | Optional fee-bearing settlement record |


### Auction (Optional)

| Type | Description |
|------|-------------|
| `cbba-bid` | CBBA auction bid |
| `cbba-assignment` | Task assignment result |

## Usage

### Generate Examples

```bash
# Using project venv
../demo/.venv/bin/python validate_examples.py

# View generated files
ls examples/
```

### Validate Against Schema

Requires the `cddl` tool:

```bash
# Install cddl (Rust)
cargo install cddl --version 0.10.7 --locked

# Validate all examples
python validate_examples.py --validate

# Compile the schema
cddl --ci compile-cddl --cddl scrap.cddl
```

The validator selects the entry rule for each file. These structural examples
include placeholder signatures. The bound request embeds the existing signed
grant but has a placeholder binding signature. Keep the original protected
bytes when verifying real tokens. For signed grant, local assignment and
API checks, run `python -B ../test-vectors/verify_profiles.py` with
`cbor2`, `secp256k1` and the same CDDL tool installed. The [optional ground
checks](ccsds/README.md) have separate inputs and dependencies.

### Code Generation

Generate Rust types from CDDL:

```bash
# Install cddl-codegen
cargo install cddl-codegen

# Generate Rust
cddl-codegen --input scrap.cddl --output ../src/types.rs
```

## Schema Design Notes

### Binary Sizes

All messages use CBOR encoding for compact binary representation:

| Message | Typical Size |
|---------|--------------|
| Capability token | 200-400 bytes |
| Bound task request | 150-250 bytes |
| Execution proof | 150-200 bytes |
| ISL wrapper overhead | ~50 bytes |

### Extensibility

Constraints and metadata maps use `* tstr => any` to allow domain-specific extensions without schema changes.

### Signature Format

All signatures use DER-encoded ECDSA with secp256k1 (70-73 bytes typical).
