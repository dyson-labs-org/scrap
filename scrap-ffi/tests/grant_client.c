/* Test client compiled against the public header. stdin is a 33-byte trusted
 * key followed by one CBOR grant; argv supplies the local execution context. */
#include "scrap.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void print_text(scrap_text_view_t view) {
    assert(fwrite(view.data, 1, view.len, stdout) == view.len);
    putchar('\n');
}

static scrap_text_view_t text(const char *s) {
    return (scrap_text_view_t){(const uint8_t *)s, strlen(s)};
}

int main(int argc, char **argv) {
    assert(argc == 5);
    uint8_t key[33], bytes[16385];
    assert(fread(key, 1, sizeof key, stdin) == sizeof key);
    size_t len = fread(bytes, 1, sizeof bytes, stdin);
    assert(!ferror(stdin));
    scrap_grant_context_t ctx = {text(argv[1]), key, sizeof key, text(argv[2]), text(argv[3]),
                                 strtoull(argv[4], NULL, 10)};
    scrap_verified_grant_t *grant = NULL;
    scrap_error_t rc = scrap_verify_execution_grant(bytes, len, &ctx, &grant);
    if (rc != SCRAP_OK) {
        assert(grant == NULL);
        puts("denied");
        return 0;
    }
    assert(grant != NULL);
    /* The device identifier is compared using its explicit byte length. */
    scrap_grant_context_t short_id = ctx;
    short_id.audience.len--;
    scrap_verified_grant_t *out = grant;
    assert(scrap_verify_execution_grant(bytes, len, &short_id, &out) == SCRAP_ERR_AUTHORIZATION_DENIED);
    assert(out == NULL);
    /* The result owns its claims even after callers reuse their input buffers. */
    memset(bytes, 0, len);
    memset(key, 0, sizeof key);
    scrap_grant_claims_t c;
    assert(scrap_verified_grant_claims(grant, &c) == SCRAP_OK);
    print_text(c.issuer);
    print_text(c.audience);
    print_text(c.subject);
    print_text(c.operation);
    print_text(c.jti);
    for (size_t i = 0; i < 33; i++) printf("%02x", (unsigned)c.commander_key[i]);
    printf("\n%" PRIu64 "\n%" PRIu64 "\n", c.valid_from, c.deadline);
    assert(scrap_verified_grant_check_time(grant, ctx.now) == SCRAP_OK);
    assert(scrap_verified_grant_check_time(grant, c.deadline) == SCRAP_ERR_TOKEN_EXPIRED);

    /* An invalid context cannot leave a successful-looking output handle. */
    out = grant;
    ctx.issuer_key = NULL;
    assert(scrap_verify_execution_grant(bytes, len, &ctx, &out) == SCRAP_ERR_NULL_POINTER);
    assert(out == NULL);
    scrap_verified_grant_free(grant);
    return 0;
}
