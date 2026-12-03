/*
 * SCRAP (Secure Capabilities and Routed Authorization Protocol) Protocol - C API
 *
 * This header provides C bindings for the SCRAP protocol library.
 * Link with: -lscrap_ffi -lpthread -ldl -lm
 */

#ifndef SCRAP_H
#define SCRAP_H

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * Error Codes
 * ============================================================================ */

typedef enum {
    SCRAP_OK = 0,
    SCRAP_ERR_NULL_POINTER = -1,
    SCRAP_ERR_INVALID_KEY = -2,
    SCRAP_ERR_INVALID_SIGNATURE = -3,
    SCRAP_ERR_VERIFICATION_FAILED = -4,
    SCRAP_ERR_CBOR_ENCODE = -5,
    SCRAP_ERR_CBOR_DECODE = -6,
    SCRAP_ERR_TOKEN_EXPIRED = -7,
    SCRAP_ERR_TOKEN_NOT_VALID_YET = -8,
    SCRAP_ERR_INVALID_CAPABILITY = -9,
    SCRAP_ERR_BUFFER_TOO_SMALL = -10,
    SCRAP_ERR_AUTHORIZATION_DENIED = -11,
    SCRAP_ERR_INTERNAL = -99,
} scrap_error_t;

/* ============================================================================
 * Opaque Types
 * ============================================================================ */

/* Opaque handle to a capability token */
typedef struct scrap_token scrap_token_t;

/* Owned proof of authorization for one operation. */
typedef struct scrap_verified_grant scrap_verified_grant_t;

/* Opaque handle to a token builder */
typedef struct scrap_token_builder scrap_token_builder_t;

/* Opaque handle to a task request */
typedef struct scrap_task_request scrap_task_request_t;

/* Opaque handle to an execution proof */
typedef struct scrap_execution_proof scrap_execution_proof_t;

/* Opaque handle to a signer (in-process key or host callback) */
typedef struct ScrapSigner scrap_signer_t;

/* ============================================================================
 * Buffer Types
 * ============================================================================ */

/* Byte buffer returned by SCRAP functions. Caller must free with scrap_buffer_free() */
typedef struct {
    uint8_t *data;
    size_t len;
} scrap_buffer_t;

/* Free a buffer allocated by SCRAP functions */
void scrap_buffer_free(scrap_buffer_t *buf);

/* ============================================================================
 * Cryptographic Functions
 * ============================================================================ */

/* Compute SHA-256 hash
 * @param data Input data
 * @param data_len Length of input data
 * @param hash_out Output buffer (must be at least 32 bytes)
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_sha256(
    const uint8_t *data,
    size_t data_len,
    uint8_t hash_out[32]
);

/* Derive public key from private key
 * @param private_key 32-byte private key
 * @param public_key_out Output buffer (must be at least 33 bytes)
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_derive_public_key(
    const uint8_t private_key[32],
    uint8_t public_key_out[33]
);

/* Sign a message
 * @param private_key 32-byte private key
 * @param message Message to sign
 * @param message_len Length of message
 * @param signature_out Output buffer for DER signature
 * @return SCRAP_OK on success, caller must free signature_out with scrap_buffer_free()
 */
scrap_error_t scrap_sign(
    const uint8_t private_key[32],
    const uint8_t *message,
    size_t message_len,
    scrap_buffer_t *signature_out
);

/* Verify a signature
 * @param public_key 33-byte compressed public key
 * @param message Original message
 * @param message_len Length of message
 * @param signature DER-encoded signature
 * @param signature_len Length of signature
 * @param valid_out Set to true if signature is valid
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_verify(
    const uint8_t public_key[33],
    const uint8_t *message,
    size_t message_len,
    const uint8_t *signature,
    size_t signature_len,
    bool *valid_out
);

/* ============================================================================
 * Signer (keeps private keys out of this library when desired)
 * ============================================================================ */

/* Host signing callback. Receives a 32-byte digest, writes a DER-encoded ECDSA
 * signature into sig_out (capacity sig_cap), sets *sig_len_out to bytes written,
 * and returns 0 on success (nonzero = failure). ctx is the opaque pointer passed
 * to scrap_signer_from_callback. Route this to an HSM / secure element / daemon
 * so the private key never enters this library's address space.
 */
typedef int32_t (*scrap_sign_callback_t)(
    void *ctx,
    const uint8_t digest[32],
    uint8_t *sig_out,
    size_t sig_cap,
    size_t *sig_len_out
);

/* Create a signer holding a raw 32-byte private key in-process (zeroized on free).
 * @return Signer handle, or NULL on error. Free with scrap_signer_free().
 */
scrap_signer_t *scrap_signer_from_key(const uint8_t private_key[32]);

/* Create a signer that delegates to a host callback (key stays external).
 * @return Signer handle (never NULL). Free with scrap_signer_free().
 */
scrap_signer_t *scrap_signer_from_callback(scrap_sign_callback_t cb, void *ctx);

/* Free a signer */
void scrap_signer_free(scrap_signer_t *signer);

/* ============================================================================
 * Token Builder
 * ============================================================================ */

/* Create a new token builder
 * @param issuer Issuer identifier (null-terminated string)
 * @param subject Subject identifier (null-terminated string)
 * @param audience Audience identifier (null-terminated string)
 * @param jti Unique token ID (null-terminated string)
 * @return New builder handle, or NULL on error
 */
scrap_token_builder_t *scrap_token_builder_new(
    const char *issuer,
    const char *subject,
    const char *audience,
    const char *jti
);

/* Free a token builder */
void scrap_token_builder_free(scrap_token_builder_t *builder);

/* Add a capability to the token
 * @param builder Builder handle
 * @param capability Capability string (e.g., "cmd:imaging:msi")
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_add_capability(
    scrap_token_builder_t *builder,
    const char *capability
);

/* Set token validity window
 * @param builder Builder handle
 * @param issued_at Unix timestamp when token was issued
 * @param expires_at Unix timestamp when token expires
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_set_validity(
    scrap_token_builder_t *builder,
    uint64_t issued_at,
    uint64_t expires_at
);

/* Set maximum area constraint
 * @param builder Builder handle
 * @param max_area_km2 Maximum area in square kilometers
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_set_max_area(
    scrap_token_builder_t *builder,
    uint64_t max_area_km2
);

/* Set maximum hops constraint
 * @param builder Builder handle
 * @param max_hops Maximum number of relay hops
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_set_max_hops(
    scrap_token_builder_t *builder,
    uint32_t max_hops
);

/* Set as delegation token
 * @param builder Builder handle
 * @param parent_jti JTI of parent token being delegated
 * @param chain_depth Depth in delegation chain (0 = root)
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_set_delegation(
    scrap_token_builder_t *builder,
    const char *parent_jti,
    uint32_t chain_depth
);

/* Build and sign the token with a raw private key (in-process convenience).
 * @param builder Builder handle (consumed, do not use after this call)
 * @param private_key 32-byte signing key
 * @param token_out Output token handle
 * @return SCRAP_OK on success
 *
 * On multi-tenant hardware, prefer scrap_token_builder_sign_with() with a
 * callback signer so the key never enters this library's address space.
 */
scrap_error_t scrap_token_builder_sign(
    scrap_token_builder_t *builder,
    const uint8_t private_key[32],
    scrap_token_t **token_out
);

/* Build and sign the token using an opaque signer (see scrap_signer_*).
 * @param builder Builder handle (consumed, do not use after this call)
 * @param signer Signer handle (in-process key or host callback)
 * @param token_out Output token handle
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_builder_sign_with(
    scrap_token_builder_t *builder,
    const scrap_signer_t *signer,
    scrap_token_t **token_out
);

/* ============================================================================
 * Token Operations
 * ============================================================================ */

/* Free a token */
void scrap_token_free(scrap_token_t *token);

/* Decode a token from CBOR bytes
 * @param cbor_data CBOR-encoded token
 * @param cbor_len Length of CBOR data
 * @param token_out Output token handle
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_decode(
    const uint8_t *cbor_data,
    size_t cbor_len,
    scrap_token_t **token_out
);

/* Encode a token to CBOR bytes
 * @param token Token handle
 * @param cbor_out Output buffer
 * @return SCRAP_OK on success, caller must free cbor_out with scrap_buffer_free()
 */
scrap_error_t scrap_token_encode(
    const scrap_token_t *token,
    scrap_buffer_t *cbor_out
);

/* Inspect a token with optional checks. For execution use scrap_verify_execution_grant.
 * @param token Token handle
 * @param current_time Current Unix timestamp (0 to skip time check)
 * @param issuer_pubkey 33-byte issuer public key (NULL to skip signature check)
 * @return SCRAP_OK if valid, error code otherwise
 */
scrap_error_t scrap_token_validate(
    const scrap_token_t *token,
    uint64_t current_time,
    const uint8_t *issuer_pubkey
);

/* Length-delimited UTF-8. len is the number of bytes, excluding any C terminator. */
typedef struct {
    const uint8_t *data;
    size_t len;
} scrap_text_view_t;

/* Supply trusted local issuer/key, this device's ID, the actual operation and
 * current Unix time. Time zero is denied. */
typedef struct {
    scrap_text_view_t issuer;
    const uint8_t *issuer_key;
    size_t issuer_key_len;  /* 33 compressed secp256k1 bytes */
    scrap_text_view_t audience;
    scrap_text_view_t operation;
    uint64_t now;
} scrap_grant_context_t;

/* Root ES256K grant, exact operation, optional time_window. Other constraints
 * and delegation are denied. On success the caller owns *out; on error *out
 * is NULL. The output slot must not alias inputs or hold the only copy of a
 * live handle. The returned handle is independent of all input buffers. */
scrap_error_t scrap_verify_execution_grant(const uint8_t *token, size_t token_len,
    const scrap_grant_context_t *context, scrap_verified_grant_t **out);

/* Text is length-delimited UTF-8, not NUL-terminated. Pointers in this view
 * remain valid only until the grant is freed. Do not modify or free them. */
typedef struct {
    scrap_text_view_t issuer, audience, subject, operation, jti;
    const uint8_t *commander_key;  /* 33 bytes for verifying the actual command */
    uint64_t valid_from, deadline; /* valid_from <= now < deadline */
} scrap_grant_claims_t;

scrap_error_t scrap_verified_grant_claims(const scrap_verified_grant_t *grant,
    scrap_grant_claims_t *out);
scrap_error_t scrap_verified_grant_check_time(const scrap_verified_grant_t *grant, uint64_t now);
void scrap_verified_grant_free(scrap_verified_grant_t *grant);

/* Get token JTI
 * @param token Token handle
 * @param jti_out Output buffer for JTI string
 * @param jti_len Size of output buffer
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_get_jti(
    const scrap_token_t *token,
    char *jti_out,
    size_t jti_len
);

/* Get token issuer
 * @param token Token handle
 * @param issuer_out Output buffer for issuer string
 * @param issuer_len Size of output buffer
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_get_issuer(
    const scrap_token_t *token,
    char *issuer_out,
    size_t issuer_len
);

/* Get token expiration time
 * @param token Token handle
 * @param exp_out Output for expiration timestamp
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_token_get_expiration(
    const scrap_token_t *token,
    uint64_t *exp_out
);

/* ============================================================================
 * Capability Matching
 * ============================================================================ */

/* Check if a granted capability authorizes a requested capability
 * @param granted The capability that was granted (e.g., "cmd:imaging:*")
 * @param requested The capability being requested (e.g., "cmd:imaging:msi")
 * @return true if granted authorizes requested
 */
bool scrap_capability_matches(
    const char *granted,
    const char *requested
);

/* ============================================================================
 * Binding and Proof Functions
 * ============================================================================ */

/* Compute binding hash for payment-capability binding
 * @param jti Token JTI
 * @param payment_hash 32-byte payment hash
 * @param hash_out Output buffer (must be at least 32 bytes)
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_compute_binding_hash(
    const char *jti,
    const uint8_t payment_hash[32],
    uint8_t hash_out[32]
);

/* Compute proof hash for execution proof
 * @param task_jti Task JTI
 * @param payment_hash 32-byte payment hash
 * @param output_hash 32-byte output hash
 * @param timestamp Execution timestamp
 * @param hash_out Output buffer (must be at least 32 bytes)
 * @return SCRAP_OK on success
 */
scrap_error_t scrap_compute_proof_hash(
    const char *task_jti,
    const uint8_t payment_hash[32],
    const uint8_t output_hash[32],
    uint64_t timestamp,
    uint8_t hash_out[32]
);

/* ============================================================================
 * Version Information
 * ============================================================================ */

/* Get library version string */
const char *scrap_version(void);

#ifdef __cplusplus
}
#endif

#endif /* SCRAP_H */
