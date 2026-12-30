/* SNMPv2c traps of the BMC's events, as phosphor-snmp's OBMC error
 * notification (enterprise 49871, the OpenBMC MIB): REGRESSIONS 174 */
#pragma once
#include <stddef.h>
#include <stdint.h>

/* the trap PDU into buf: its length, 0 if it doesn't fit */
size_t snmp_trap_v2c(uint8_t *buf, size_t cap, const char *community, uint32_t uptime_cs, uint32_t id, uint64_t when,
                     int severity, const char *msg);
