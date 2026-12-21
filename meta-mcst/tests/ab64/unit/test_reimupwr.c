/* reimupwr.c against fake state managers (simulated time): what it sets on
 * D-Bus and when. Native, no hardware: test_static.py S77. */
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define main reimupwr_main
#include "reimupwr.c"
#undef main

static jmp_buf s_end;
static int s_ms, s_until, s_power, s_off_at, s_restart_at, s_up_at;
static int s_host, s_chassis;          /* what the managers say: 1 on, 0 off */
static int s_set_host, s_set_chassis;  /* sets: each one is a journal line there */
static int s_targets;

int reimu_readfile(const char *name, char **buf, size_t *size) { (void)name; (void)buf; (void)size; return 2; }
int reimu_writefile(const char *name, const void *buf, size_t size) { (void)name; (void)buf; (void)size; return 0; }
void reimu_message(FILE *f, const char *fmt, ...) { (void)f; (void)fmt; }
char *reimu_gettime(void) { return "now"; }
void reimu_cancel(int code, const char *fmt, ...) { (void)fmt; exit(code); }
int reimu_get_gpio_by_name(const char *name) { (void)name; return s_power; }

void reimu_msleep(long value, volatile int *req)
{
    (void)req;
    s_ms += value;
    if (s_off_at && s_ms >= s_off_at) s_power = 0;
    if (s_restart_at && s_ms >= s_restart_at) { s_restart_at = 0; s_host = s_chassis = 0; }
    if (s_ms >= s_until) longjmp(s_end, 1);
}

static int *value_of(const char *property) { return strcmp(property, "CurrentHostState") ? &s_chassis : &s_host; }
static int on(const char *value) { return strstr(value, "Running") || strstr(value, "PowerState.On"); }

int reimu_dbus_set_property_str(const char *s, const char *o, const char *i, const char *property, const char *value)
{
    (void)s; (void)o; (void)i;
    if (s_ms < s_up_at) return 26;
    if (strcmp(property, "CurrentHostState")) s_set_chassis++; else s_set_host++;
    *value_of(property) = on(value);
    return 0;
}

int reimu_dbus_property_str_is(const char *s, const char *o, const char *i, const char *property, const char *value)
{
    (void)s; (void)o; (void)i;
    if (s_ms < s_up_at) return -1;
    return *value_of(property) == on(value);
}

int reimu_dbus_call_method(const char *d, const char *p, const char *i, const char *m)
{
    (void)d; (void)p; (void)i; (void)m;
    return s_ms < s_up_at ? 34 : 0;
}

void reimu_dbus_manage_service(const char *service, const char *command) { (void)service; (void)command; s_targets++; }

static int s_pass, s_fail;
#define CHECK(c, ...) do { int ok_ = !!(c); ok_ ? s_pass++ : s_fail++; printf("%s ", ok_ ? "PASS" : "FAIL"); printf(__VA_ARGS__); puts(""); } while (0)

/* the daemon's state is static: one case per process start would be cleaner,
 * but its first pass (old_pgood -1) sets whatever was left */
static void run(int power, int secs, int off_at, int restart_at, int up_at)
{
    s_ms = 0; s_until = secs * 1000; s_power = power;
    s_off_at = off_at * 1000; s_restart_at = restart_at * 1000; s_up_at = up_at * 1000;
    s_host = s_chassis = s_set_host = s_set_chassis = 0;
    success = 0;
    if (!setjmp(s_end)) reimupwr_main();
}

int main(void)
{
    run(1, 3600, 0, 0, 0);
    CHECK(s_host && s_chassis, "platform on: both states on");
    CHECK(s_set_host == 1 && s_set_chassis == 1, "an hour with nothing changing: each set once (host %d, chassis %d)", s_set_host, s_set_chassis);
    run(1, 120, 0, 60, 0);
    CHECK(s_host && s_chassis, "the state managers restarted (Off again): put right");
    CHECK(s_set_host == 2 && s_set_chassis == 2, "by one more set (host %d, chassis %d)", s_set_host, s_set_chassis);
    run(1, 120, 60, 0, 0);
    CHECK(!s_host && !s_chassis && s_set_host == 2 && s_set_chassis == 2, "power off: both off, one more set (host %d, chassis %d)", s_set_host, s_set_chassis);
    run(1, 120, 0, 0, 30);
    CHECK(s_host && s_chassis && s_set_host == 1, "managers up 30 s late: set then, once (host %d)", s_set_host);
    printf("%d checks, %d failed\n", s_pass + s_fail, s_fail);
    return s_fail ? 1 : 0;
}
