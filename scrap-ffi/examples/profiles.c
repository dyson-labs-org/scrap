/* Offline service-mode example. Build and run with tests/check_profiles.py.
 * Only public test assignments, provisioned before any messages arrive. */
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "scrap.h"
#include "profile_vectors.h" /* static byte arrays from the verified examples */

#define TEXT(s) ((scrap_view_v1_t){(const uint8_t *)(s), sizeof(s) - 1})
#define BYTES(a) ((scrap_view_v1_t){(a), sizeof(a)})
#define LIST(a) ((scrap_views_v1_t){(a), sizeof(a) / sizeof((a)[0])})

/* The paid example assumes verified local funding for this exact W and
 * instant only. No invoices, network calls, fee actions or settlement. */
static int32_t approved(const void *state, scrap_view_v1_t w, scrap_instant_v1_t latest) {
    const scrap_view_v1_t *funded = state;
    return latest.seconds == 110 && latest.nanos == 0 &&
           w.len == funded->len && !memcmp(w.data, funded->data, w.len);
}

static int32_t unexpected(const void *state, scrap_view_v1_t w, scrap_instant_v1_t latest) {
    (void)state;
    (void)w;
    (void)latest;
    fputs("Unexpected funding check\n", stderr);
    exit(EXIT_FAILURE);
}

static void expect(int32_t got, int32_t expected, const char *name) {
    if (got != expected) {
        fprintf(stderr, "%s expected %" PRId32 ", got %" PRId32 "\n", name, expected, got);
        exit(EXIT_FAILURE);
    }
}

static int32_t verify(scrap_profile_v1_t call, uint32_t operation) {
    call.operation = operation;
    return scrap_profile_verify_v1(SCRAP_PROFILE_ABI_V1, sizeof call, &call);
}

static void check(const char *name, scrap_profile_v1_t call, uint32_t operation, int32_t expected) {
    int32_t result = verify(call, operation);
    expect(result, expected, name);
    printf("case %s %" PRId32 "\n", name, result);
}

/* FFI shape errors have no corresponding safe Rust input. */
static void boundary_checks(scrap_profile_v1_t base) {
    expect(scrap_profile_verify_v1(2, sizeof base, NULL), SCRAP_PROFILE_VERSION, "version");
    expect(scrap_profile_verify_v1(1, sizeof base - 1, NULL), SCRAP_PROFILE_VERSION, "size");
    expect(scrap_profile_verify_v1(1, sizeof base, NULL), SCRAP_PROFILE_INVALID, "null");
    expect(verify(base, UINT32_MAX), SCRAP_PROFILE_UNSUPPORTED, "operation");
    scrap_profile_v1_t p = base;
    p.input.data = NULL;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "null input");
    p = base;
    p.input.len = SIZE_MAX;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "overflow");
    p = base;
    p.assignment.external_refs.count = SIZE_MAX;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_TOO_LARGE, "count");
    p = base;
    p.root.issuer_key.len--;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "short key");
    p = base;
    p.assignment.recipient = TEXT("\xff");
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "UTF-8");
    p = base;
    p.agreement.mode = UINT32_MAX;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_UNSUPPORTED, "unknown mode");
    p = base;
    p.agreement.terms.len = 0;
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_MISSING_TERMS, "empty terms");
    p = base;
    p.agreement.payment_hash = BYTES(payment_hash);
    expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "payment fields");
    p = base;
    p.dispatch.latest.nanos = 1000000000;
    expect(verify(p, SCRAP_PROFILE_DISPATCH), SCRAP_PROFILE_INVALID, "bad clock fraction");
    p = base;
    p.products.data = NULL;
    expect(verify(p, SCRAP_PROFILE_RECEIPT), SCRAP_PROFILE_INVALID, "null products");
}

static void example(bool paid) {
    const scrap_view_v1_t required[] = {
        TEXT("scrap-attempt/1"), TEXT("scrap-context/1"), TEXT("scrap-mode/1")
    };
    const scrap_view_v1_t modes[] = {TEXT("execution-only"), TEXT("paid")};
    const scrap_view_v1_t ids[] = {paid ? TEXT("image-ext") : TEXT("image")};
    const scrap_view_v1_t refs[] = {TEXT("scope-1/ref-42/v2")};
    const scrap_view_v1_t products[] = {TEXT("preview bytes")};
    const scrap_view_v1_t funded = BYTES(paid_request);
    scrap_profile_v1_t call = {
        .assignment = {
            .customer = TEXT("customer"),
            .order_id = paid ? TEXT("order-18") : TEXT("order-17"), .revision = 2,
            .coordinator = TEXT("ops"), .task_id = paid ? TEXT("preview-ext") : TEXT("preview"),
            .attempt_id = paid ? TEXT("try-4") : TEXT("try-2"),
            .predecessor = paid ? TEXT("try-3") : TEXT("try-1"),
            .deliverable_ids = LIST(ids),
            .issuer = TEXT("operator"), .executor = TEXT("worker"), .recipient = TEXT("receiver"),
            .input_digest = BYTES(input_digest),
            .operation = TEXT("task:execute:preview"), .recipe_version = TEXT("v3"),
            .start = 105, .deadline = 120, .max_output_bytes = 1024,
            .configuration_id = TEXT("scale"), .configuration_revision = 1,
            .configuration_digest = BYTES(config_digest),
        },
        .root = {
            .jti = paid ? TEXT("grant-scoped") : TEXT("grant-ground"), .subject = TEXT("customer"),
            .issued_at = 100, .expires = 120, .has_window = 1, .window_start = 105, .window_end = 120,
            .issuer_key = BYTES(issuer_key), .command_key = BYTES(command_key),
            .executor_key = BYTES(executor_key),
        },
        .agreement = {
            .required = LIST(required), .supported = LIST(modes),
            .terms = paid ? BYTES(paid_terms) : BYTES(offline_terms),
            .mode = paid ? SCRAP_PROFILE_PAID : SCRAP_PROFILE_EXECUTION_ONLY,
        },
        .context = paid ? BYTES(paid_context) : BYTES(offline_context),
        .input = TEXT("archived scene"), .configuration = TEXT("scale=2"),
        .grant = paid ? BYTES(paid_grant) : BYTES(offline_grant),
        .selection = paid ? BYTES(paid_selection) : BYTES(offline_selection),
        .request = paid ? BYTES(paid_request) : BYTES(offline_request),
        .admission = {{105, 0}, {105, 0}}, .dispatch = {{110, 0}, {110, 0}},
        .funded_and_timely = paid ? approved : unexpected, .user_data = &funded,
        .receipt = paid ? BYTES(paid_receipt) : BYTES(offline_receipt),
        .started_at = 110, .products = LIST(products),
    };
    if (paid) {
        call.assignment.external_refs = LIST(refs);
        call.agreement.payment_hash = BYTES(payment_hash);
        call.agreement.amount_msat = 3500;
        call.agreement.timeout_blocks = 144;
    }

    check("context", call, SCRAP_PROFILE_BIND, SCRAP_PROFILE_OK);
    check("grant", call, SCRAP_PROFILE_GRANT, SCRAP_PROFILE_OK);
    check("admission", call, SCRAP_PROFILE_ADMIT, SCRAP_PROFILE_OK);
    check(paid ? "paid-dispatch" : "offline-dispatch", call, SCRAP_PROFILE_DISPATCH, SCRAP_PROFILE_OK);
    check("historical", call, SCRAP_PROFILE_HISTORY, SCRAP_PROFILE_OK);
    check("receipt", call, SCRAP_PROFILE_RECEIPT, SCRAP_PROFILE_OK);

    scrap_profile_v1_t p = call;
    if (paid) {
        p.dispatch.latest.nanos = 1; /* funding is only confirmed through 110.0 */
        expect(verify(p, SCRAP_PROFILE_DISPATCH), SCRAP_PROFILE_FUNDING, "stale funding");
        p = call;
        p.agreement.amount_msat = 0;
        expect(verify(p, SCRAP_PROFILE_BIND), SCRAP_PROFILE_INVALID, "zero amount");
        p = call;
        p.funded_and_timely = unexpected;
        expect(verify(p, SCRAP_PROFILE_ADMIT), SCRAP_PROFILE_OK, "admission skips funding");
        expect(verify(p, SCRAP_PROFILE_RECEIPT), SCRAP_PROFILE_OK, "history skips funding");
        p.funded_and_timely = NULL;
        check("missing-funding", p, SCRAP_PROFILE_DISPATCH, SCRAP_PROFILE_FUNDING);
        p = call;
        p.receipt = BYTES(offline_receipt); /* same executor, different authentic assignment */
        check("other-receipt", p, SCRAP_PROFILE_RECEIPT, SCRAP_PROFILE_ASSERTION);
        p = call;
        p.agreement.mode = SCRAP_PROFILE_EXECUTION_ONLY;
        p.agreement.payment_hash = (scrap_view_v1_t){0};
        p.agreement.amount_msat = 0;
        p.agreement.timeout_blocks = 0;
        check("downgrade", p, SCRAP_PROFILE_HISTORY, SCRAP_PROFILE_SELECTION);
    } else {
        p.agreement.supported = (scrap_views_v1_t){&modes[1], 1};
        check("unsupported", p, SCRAP_PROFILE_BIND, SCRAP_PROFILE_UNSUPPORTED);
        p = call;
        p.request.len--;
        check("invalid-request", p, SCRAP_PROFILE_HISTORY, SCRAP_PROFILE_MALFORMED);
        p = call;
        p.input = TEXT("changed");
        check("wrong-input", p, SCRAP_PROFILE_BIND, SCRAP_PROFILE_INPUT);
        p = call;
        p.assignment.revision++;
        check("revision", p, SCRAP_PROFILE_BIND, SCRAP_PROFILE_CONTEXT);
        p = call;
        p.assignment.recipient = TEXT("other");
        check("recipient", p, SCRAP_PROFILE_BIND, SCRAP_PROFILE_CONTEXT);
        p = call;
        p.admission = (scrap_bounds_v1_t){{120, 0}, {120, 0}};
        check("expired", p, SCRAP_PROFILE_ADMIT, SCRAP_PROFILE_EXPIRED);
        p = call;
        p.dispatch = (scrap_bounds_v1_t){{120, 0}, {120, 0}};
        check("expired-dispatch", p, SCRAP_PROFILE_DISPATCH, SCRAP_PROFILE_EXPIRED);
        p.dispatch.earliest.seconds = 119;
        check("uncertain", p, SCRAP_PROFILE_DISPATCH, SCRAP_PROFILE_UNCERTAIN);
        boundary_checks(call);
    }
}

int main(void) {
    example(false);
    example(true);
    return EXIT_SUCCESS;
}
