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
    SCRAP_ERR_INTERNAL = -99,
} scrap_error_t;

/* ============================================================================
 * Opaque Types
 * ============================================================================ */

/* Opaque handle to a capability token */
typedef struct scrap_token scrap_token_t;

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

/* Validate a token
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

/* Execution profiles. See scrap-ffi/README.md for the trust and timing contract.
 * This ABI is independent of scrap_version() and the legacy scrap_error_t.
 * All structures use the platform C ABI with ordinary alignment and no packing.
 * Zero-initialize before populating fields. Valid descriptors can be reused
 * across operations. Fields unrelated to the operation are ignored. */
#define SCRAP_PROFILE_ABI_V1 1u

/* Operations. Every operation also performs BIND. No operation executes work. */
#define SCRAP_PROFILE_BIND       1u  /* check assignment, policy, C, input, config */
#define SCRAP_PROFILE_GRANT      2u  /* authenticate G + S */
#define SCRAP_PROFILE_ADMIT      3u  /* authenticate W at admission */
#define SCRAP_PROFILE_DISPATCH   4u  /* repeat admission + final time and funding */
#define SCRAP_PROFILE_HISTORY    5u  /* authenticate W without current time */
#define SCRAP_PROFILE_RECEIPT    6u  /* history + verify V at retained start */

#define SCRAP_PROFILE_EXECUTION_ONLY 1u
#define SCRAP_PROFILE_PAID           2u

/* Stable int32_t results. Only OK denotes success for the requested operation. */
#define SCRAP_PROFILE_OK               0
#define SCRAP_PROFILE_VERSION       (-100)
#define SCRAP_PROFILE_INVALID       (-101)
#define SCRAP_PROFILE_UNSUPPORTED   (-102)
#define SCRAP_PROFILE_MISSING_TERMS (-103)
#define SCRAP_PROFILE_MALFORMED     (-104)
#define SCRAP_PROFILE_SELECTION     (-105)
#define SCRAP_PROFILE_CONFIRMATION  (-106)
#define SCRAP_PROFILE_ASSERTION     (-107)
#define SCRAP_PROFILE_FUNDING       (-108)
#define SCRAP_PROFILE_ASSIGNMENT    (-109)
#define SCRAP_PROFILE_INTERVAL      (-110)
#define SCRAP_PROFILE_TOO_LARGE     (-111)
#define SCRAP_PROFILE_CONTEXT       (-112)
#define SCRAP_PROFILE_INPUT         (-113)
#define SCRAP_PROFILE_CONFIGURATION (-114)
#define SCRAP_PROFILE_SIGNATURE     (-115)
#define SCRAP_PROFILE_WRONG_GRANT   (-116)
#define SCRAP_PROFILE_WRONG_REQUEST (-117)
#define SCRAP_PROFILE_WRONG_RECEIPT (-118)
#define SCRAP_PROFILE_EARLY         (-119)
#define SCRAP_PROFILE_EXPIRED       (-120)
#define SCRAP_PROFILE_UNCERTAIN     (-121)
#define SCRAP_PROFILE_PRODUCTS      (-122)
#define SCRAP_PROFILE_INTERNAL      (-199)

/* Byte lengths exclude terminators. Text is UTF-8. NULL,0 means absent.
 * For present empty bytes use a non-NULL pointer and length zero. Each list
 * is an array of views with count elements, NULL permitted for count zero. */
typedef struct {
    const uint8_t *data;
    size_t len;
} scrap_view_v1_t;

typedef struct {
    const scrap_view_v1_t *data;
    size_t count;
} scrap_views_v1_t;

typedef struct {
    scrap_view_v1_t customer, order_id;
    uint64_t revision;
    scrap_view_v1_t coordinator, task_id, attempt_id, predecessor; /* predecessor optional */
    scrap_views_v1_t deliverable_ids;
    scrap_view_v1_t issuer, executor, recipient, input_digest; /* digest 32 bytes */
    scrap_view_v1_t operation, recipe_version;
    uint64_t start, deadline, max_output_bytes;
    scrap_view_v1_t configuration_id, configuration_digest; /* both absent or ID + 32 bytes */
    uint64_t configuration_revision; /* zero when absent */
    scrap_views_v1_t external_refs; /* opaque bytes */
} scrap_assignment_v1_t;

typedef struct {
    scrap_view_v1_t jti, subject;
    uint64_t issued_at, expires;
    uint32_t has_window; /* 0 or 1 */
    uint64_t window_start, window_end; /* zero when absent */
    scrap_view_v1_t issuer_key, command_key, executor_key; /* 33 bytes each */
} scrap_root_v1_t;

typedef struct {
    scrap_views_v1_t required, supported; /* complete mandatory profiles and supported modes */
    scrap_view_v1_t terms;
    uint32_t mode;
    scrap_view_v1_t payment_hash; /* paid only, 32 bytes */
    uint64_t amount_msat;         /* paid only, positive */
    uint32_t timeout_blocks;      /* paid only, positive */
} scrap_agreement_v1_t;

typedef struct {
    uint64_t seconds; /* Unix */
    uint32_t nanos;   /* 0..999999999 */
} scrap_instant_v1_t;

typedef struct {
    scrap_instant_v1_t earliest, latest; /* inclusive */
} scrap_bounds_v1_t;

/* Trusted local policy for paid dispatch only. Return exactly 1 for verified
 * funding AND sufficient remaining HTLC time for this authenticated W, its
 * assignment and terms through latest. Use prevalidated records in user_data.
 * No blocking, side effects, unwinding, longjmp or retention of borrowed W. */
typedef int32_t (*scrap_funding_v1_t)(const void *user_data,
                                     scrap_view_v1_t request,
                                     scrap_instant_v1_t latest);

typedef struct {
    uint32_t operation;
    scrap_assignment_v1_t assignment;
    scrap_root_v1_t root;
    scrap_agreement_v1_t agreement;
    scrap_view_v1_t context, input, configuration; /* configuration optional */
    scrap_view_v1_t grant, selection; /* GRANT only */
    scrap_view_v1_t request; /* ADMIT, DISPATCH, HISTORY, RECEIPT */
    scrap_bounds_v1_t admission; /* ADMIT and DISPATCH */
    scrap_bounds_v1_t dispatch; /* DISPATCH only */
    scrap_funding_v1_t funded_and_timely;
    const void *user_data;
    scrap_view_v1_t receipt; /* RECEIPT only */
    uint64_t started_at;     /* retained whole Unix seconds */
    scrap_views_v1_t products; /* actual bytes in deliverable order */
} scrap_profile_v1_t;

/* Pass SCRAP_PROFILE_ABI_V1 and sizeof(scrap_profile_v1_t). A mismatch
 * returns VERSION before accessing call. Supply independent trusted policy,
 * assignment, keys, clock bounds and evidence. All memory stays caller-owned,
 * initialized, readable and immutable through return, including callbacks.
 * No output buffers, allocations to release, replay store or side effects.
 * Reentrant with thread-safe caller inputs. Success never implies delivery,
 * acceptance, settlement or authorization to bypass external controls. */
int32_t scrap_profile_verify_v1(uint32_t version, size_t size,
                                const scrap_profile_v1_t *call);

#ifdef __cplusplus
}
#endif

#endif /* SCRAP_H */
