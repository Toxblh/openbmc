/* SNMPv2c trap encoding (BER), no net-snmp: reimu-logd sends the BMC's
 * events to the destinations phosphor-snmp keeps (REGRESSIONS 174) */
#include "snmp-trap.h"

#include <string.h>

/* a growing buffer; bad once anything didn't fit */
struct buf
{
    uint8_t *b;
    size_t cap, n;
    int bad;
};

static void put(struct buf *o, const void *p, size_t n)
{
    if (o->bad || o->n + n > o->cap)
    {
        o->bad = 1;
        return;
    }
    memcpy(o->b + o->n, p, n);
    o->n += n;
}

/* a TLV whose value is v (n bytes, up to 64 KiB) */
static void tlv(struct buf *o, uint8_t tag, const void *v, size_t n)
{
    uint8_t h[4];
    size_t k = 0;
    h[k++] = tag;
    if (n < 0x80) h[k++] = (uint8_t)n;
    else if (n < 0x100) h[k++] = 0x81, h[k++] = (uint8_t)n;
    else h[k++] = 0x82, h[k++] = (uint8_t)(n >> 8), h[k++] = (uint8_t)n;
    put(o, h, k);
    put(o, v, n);
}

/* an unsigned value, minimal and positive (a leading 0 for the top bit) */
static void uint_tlv(struct buf *o, uint8_t tag, uint64_t v)
{
    uint8_t t[9], r[9];
    size_t n = 0;
    do
    {
        t[n++] = (uint8_t)v;
        v >>= 8;
    } while (v);
    if (t[n - 1] & 0x80) t[n++] = 0;
    for (size_t i = 0; i < n; i++) r[i] = t[n - 1 - i];
    tlv(o, tag, r, n);
}

static void int_tlv(struct buf *o, int32_t v)
{
    if (v >= 0)
    {
        uint_tlv(o, 0x02, (uint64_t)v);
        return;
    }
    uint8_t r[4] = { (uint8_t)(v >> 24), (uint8_t)(v >> 16), (uint8_t)(v >> 8), (uint8_t)v };
    size_t s = 0;
    while (s < 3 && r[s] == 0xff && (r[s + 1] & 0x80)) s++;
    tlv(o, 0x02, r + s, 4 - s);
}

static void oid_tlv(struct buf *o, const uint32_t *a, size_t n)
{
    uint8_t r[64];
    size_t k = 0;
    r[k++] = (uint8_t)(a[0] * 40 + a[1]);
    for (size_t i = 2; i < n; i++)
    {
        uint8_t t[5];
        size_t m = 0;
        uint32_t v = a[i];
        do
        {
            t[m++] = v & 0x7f;
            v >>= 7;
        } while (v);
        while (m--) r[k++] = t[m] | (m ? 0x80 : 0);
    }
    tlv(o, 0x06, r, k);
}

/* the contents of in as a constructed TLV in o */
static void wrap(struct buf *o, uint8_t tag, const struct buf *in)
{
    if (in->bad) o->bad = 1;
    else tlv(o, tag, in->b, in->n);
}

static const uint32_t SYSUPTIME[] = { 1, 3, 6, 1, 2, 1, 1, 3, 0 };
static const uint32_t TRAPOID[] = { 1, 3, 6, 1, 6, 3, 1, 1, 4, 1, 0 };
static const uint32_t OBMC_ERROR[] = { 1, 3, 6, 1, 4, 1, 49871, 1, 0, 0, 1 };
static const uint32_t OBMC_ID[] = { 1, 3, 6, 1, 4, 1, 49871, 1, 0, 1, 1 };
static const uint32_t OBMC_TIME[] = { 1, 3, 6, 1, 4, 1, 49871, 1, 0, 1, 2 };
static const uint32_t OBMC_SEV[] = { 1, 3, 6, 1, 4, 1, 49871, 1, 0, 1, 3 };
static const uint32_t OBMC_MSG[] = { 1, 3, 6, 1, 4, 1, 49871, 1, 0, 1, 4 };

size_t snmp_trap_v2c(uint8_t *out, size_t cap, const char *community, uint32_t uptime_cs, uint32_t id, uint64_t when,
                     int severity, const char *msg)
{
    size_t ml = strlen(msg);
    if (ml > 1000) ml = 1000;
    uint8_t vbs[1400], one[1200], pdu[1450], msgb[1500];
    struct buf vb = { vbs, sizeof(vbs), 0, 0 };
    struct buf b1;
    /* the varbinds, each a SEQUENCE of its OID and value */
    for (int i = 0; i < 6; i++)
    {
        b1 = (struct buf){ one, sizeof(one), 0, 0 };
        switch (i)
        {
        case 0: oid_tlv(&b1, SYSUPTIME, 9); uint_tlv(&b1, 0x43, uptime_cs); break;
        case 1: oid_tlv(&b1, TRAPOID, 11); oid_tlv(&b1, OBMC_ERROR, 11); break;
        case 2: oid_tlv(&b1, OBMC_ID, 11); uint_tlv(&b1, 0x42, id); break;
        case 3: oid_tlv(&b1, OBMC_TIME, 11); uint_tlv(&b1, 0x46, when); break;
        case 4: oid_tlv(&b1, OBMC_SEV, 11); int_tlv(&b1, severity); break;
        default: oid_tlv(&b1, OBMC_MSG, 11); tlv(&b1, 0x04, msg, ml); break;
        }
        wrap(&vb, 0x30, &b1);
    }
    struct buf p = { pdu, sizeof(pdu), 0, 0 };
    int_tlv(&p, (int32_t)(id & 0x7fffffff)); /* request-id */
    int_tlv(&p, 0);                          /* error-status */
    int_tlv(&p, 0);                          /* error-index */
    wrap(&p, 0x30, &vb);
    struct buf m = { msgb, sizeof(msgb), 0, 0 };
    int_tlv(&m, 1); /* SNMPv2c */
    tlv(&m, 0x04, community, strlen(community));
    wrap(&m, 0xa7, &p);
    struct buf top = { out, cap, 0, 0 };
    wrap(&top, 0x30, &m);
    return top.bad ? 0 : top.n;
}
