/* snmp-trap.c: the trap decoded back field by field (a minimal BER reader) */
#include "snmp-trap.h"

#include <stdio.h>
#include <string.h>

static int fails, checks;
#define CHECK(c, ...)                                                                                                  \
    do                                                                                                                 \
    {                                                                                                                  \
        checks++;                                                                                                      \
        if (!(c))                                                                                                      \
        {                                                                                                              \
            fails++;                                                                                                   \
            printf("  FAIL %s:%d: ", __FILE__, __LINE__);                                                              \
            printf(__VA_ARGS__);                                                                                       \
            printf("\n");                                                                                              \
        }                                                                                                              \
    } while (0)

struct r
{
    const uint8_t *p, *end;
};

/* the next TLV: its tag, value and length; 0 on a bad one */
static int next(struct r *r, uint8_t *tag, const uint8_t **v, size_t *n)
{
    if (r->end - r->p < 2) return 0;
    *tag = *r->p++;
    size_t l = *r->p++;
    if (l & 0x80)
    {
        int k = l & 0x7f;
        if (k > 2 || r->end - r->p < k) return 0;
        l = 0;
        while (k--) l = l << 8 | *r->p++;
    }
    if ((size_t)(r->end - r->p) < l) return 0;
    *v = r->p, *n = l;
    r->p += l;
    return 1;
}

static long long num(const uint8_t *v, size_t n)
{
    long long x = (n && (v[0] & 0x80)) ? -1 : 0;
    for (size_t i = 0; i < n; i++) x = x << 8 | v[i];
    return x;
}

static unsigned long long unum(const uint8_t *v, size_t n)
{
    unsigned long long x = 0;
    for (size_t i = 0; i < n; i++) x = x << 8 | v[i];
    return x;
}

static void oid_str(const uint8_t *v, size_t n, char *o, size_t cap)
{
    size_t k = snprintf(o, cap, "%d.%d", v[0] / 40, v[0] % 40);
    unsigned long x = 0;
    for (size_t i = 1; i < n; i++)
    {
        x = x << 7 | (v[i] & 0x7f);
        if (!(v[i] & 0x80))
        {
            k += snprintf(o + k, cap - k, ".%lu", x);
            x = 0;
        }
    }
}

int main(void)
{
    uint8_t b[1500];
    const char *msg = "CPU fan 6-004c: 0 rpm at most in 8 s at 100%: FAN FAILURE";
    size_t n = snmp_trap_v2c(b, sizeof(b), "public", 123456, 4242, 1798500000123ull, 3, msg);
    CHECK(n > 0, "encoded (%zu bytes)", n);
    struct r top = { b, b + n };
    uint8_t t;
    const uint8_t *v;
    size_t l;
    CHECK(next(&top, &t, &v, &l) && t == 0x30 && top.p == b + n, "one SEQUENCE, the whole message");
    struct r m = { v, v + l };
    CHECK(next(&m, &t, &v, &l) && t == 0x02 && num(v, l) == 1, "version 1 (SNMPv2c)");
    CHECK(next(&m, &t, &v, &l) && t == 0x04 && l == 6 && !memcmp(v, "public", 6), "community public");
    CHECK(next(&m, &t, &v, &l) && t == 0xa7, "SNMPv2-Trap-PDU");
    struct r pdu = { v, v + l };
    CHECK(next(&pdu, &t, &v, &l) && t == 0x02 && num(v, l) == 4242, "request-id");
    CHECK(next(&pdu, &t, &v, &l) && num(v, l) == 0 && next(&pdu, &t, &v, &l) && num(v, l) == 0, "error-status, error-index 0");
    CHECK(next(&pdu, &t, &v, &l) && t == 0x30, "varbinds");
    struct r vb = { v, v + l };
    static const char *want_oid[] = { "1.3.6.1.2.1.1.3.0", "1.3.6.1.6.3.1.1.4.1.0", "1.3.6.1.4.1.49871.1.0.1.1",
                                      "1.3.6.1.4.1.49871.1.0.1.2", "1.3.6.1.4.1.49871.1.0.1.3", "1.3.6.1.4.1.49871.1.0.1.4" };
    for (int i = 0; i < 6; i++)
    {
        CHECK(next(&vb, &t, &v, &l) && t == 0x30, "varbind %d", i);
        struct r one = { v, v + l };
        char o[80];
        CHECK(next(&one, &t, &v, &l) && t == 0x06, "varbind %d: an OID", i);
        oid_str(v, l, o, sizeof(o));
        CHECK(!strcmp(o, want_oid[i]), "varbind %d: %s, want %s", i, o, want_oid[i]);
        CHECK(next(&one, &t, &v, &l), "varbind %d: a value", i);
        if (i == 0) CHECK(t == 0x43 && unum(v, l) == 123456, "sysUpTime TimeTicks 123456");
        if (i == 1)
        {
            oid_str(v, l, o, sizeof(o));
            CHECK(t == 0x06 && !strcmp(o, "1.3.6.1.4.1.49871.1.0.0.1"), "snmpTrapOID: the OBMC error notification (%s)", o);
        }
        if (i == 2) CHECK(t == 0x42 && unum(v, l) == 4242, "error id Unsigned32");
        if (i == 3) CHECK(t == 0x46 && unum(v, l) == 1798500000123ull, "timestamp Counter64");
        if (i == 4) CHECK(t == 0x02 && num(v, l) == 3, "severity 3");
        if (i == 5) CHECK(t == 0x04 && l == strlen(msg) && !memcmp(v, msg, l), "the message");
    }
    CHECK(vb.p == vb.end, "six varbinds, nothing more");
    /* a long message: cut, still one valid message */
    char big[3000];
    memset(big, 'x', sizeof(big) - 1);
    big[sizeof(big) - 1] = 0;
    n = snmp_trap_v2c(b, sizeof(b), "public", 1, 1, 1, 2, big);
    struct r t2 = { b, b + n };
    CHECK(n > 1000 && n < sizeof(b) && next(&t2, &t, &v, &l) && t2.p == b + n, "a 3000-byte message cut to 1000: valid (%zu)", n);
    CHECK(snmp_trap_v2c(b, 40, "public", 1, 1, 1, 2, msg) == 0, "too small a buffer: 0");
    printf("%d checks, %d failed\n", checks, fails);
    return fails != 0;
}
