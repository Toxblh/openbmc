FILESEXTRAPATHS_prepend := "${THISDIR}:"
SRC_URI += " file://0004-wait-online-any-interface.patch file://wait-online-boot-only.conf "

do_install_append() {
    rm ${D}/usr/lib/sysctl.d/50-coredump.conf
    install -d ${D}${systemd_system_unitdir}/systemd-networkd-wait-online.service.d
    install -m 0644 ${WORKDIR}/wait-online-boot-only.conf ${D}${systemd_system_unitdir}/systemd-networkd-wait-online.service.d/
}
