/* Test-only adapter. The generated include has public inputs and no verdicts. */
#include "scrap.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    scrap_view_v1_t request;
    uint64_t latest_ns;
} funding_t;

typedef struct {
    const char *jti;
    scrap_view_v1_t payment, output, key, signature, message;
    uint64_t timestamp;
} legacy_t;

typedef struct {
    scrap_profile_v1_t call;
    funding_t funding;
    legacy_t legacy;
} fixture_t;

#include "inputs.h"

static int32_t approved(const void *state, scrap_view_v1_t w, scrap_instant_v1_t time) {
    const funding_t *record = state;
    return record->latest_ns / 1000000000 == time.seconds &&
           record->latest_ns % 1000000000 == time.nanos &&
           record->request.len == w.len && !memcmp(record->request.data, w.data, w.len);
}

static int32_t legacy(const legacy_t *v) {
    uint8_t hash[32], computed[32];
    bool valid = false;
    if (v->payment.len != 32 || v->key.len != 33 || (v->output.data && v->output.len != 32))
        exit(EXIT_FAILURE);
    scrap_error_t status = v->output.data
        ? scrap_compute_proof_hash(v->jti, v->payment.data, v->output.data, v->timestamp, computed)
        : scrap_compute_binding_hash(v->jti, v->payment.data, computed);
    scrap_sha256(v->message.data, v->message.len, hash);
    if (status != SCRAP_OK || memcmp(hash, computed, sizeof hash) ||
        scrap_verify(v->key.data, v->message.data, v->message.len,
                     v->signature.data, v->signature.len, &valid) != SCRAP_OK)
        exit(EXIT_FAILURE);
    return valid ? SCRAP_PROFILE_OK : SCRAP_PROFILE_SIGNATURE;
}

int main(void) {
    for (size_t i = 0; i < sizeof fixtures / sizeof fixtures[0]; ++i) {
        const fixture_t *f = &fixtures[i];
        if (f->legacy.jti) {
            printf("%" PRId32 "\n", legacy(&f->legacy));
            continue;
        }
        scrap_profile_v1_t call = f->call;
        if (f->funding.request.data) {
            call.funded_and_timely = approved;
            call.user_data = &f->funding;
        }
        printf("%" PRId32 "\n", scrap_profile_verify_v1(SCRAP_PROFILE_ABI_V1, sizeof call, &call));
    }
    return EXIT_SUCCESS;
}
