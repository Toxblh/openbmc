FILESEXTRAPATHS_prepend := "${THISDIR}/files:"
SRC_URI += " file://0000-allow-connect-from-all-ip-addresses.patch file://0001-add-vnc-auth.patch "
# the mouse has a wheel (VNC buttons 4-7; reimu-kvm writes the same 7-byte report)
SRC_URI += " file://0002-mouse-wheel.patch "
# the HID writer: never blocks on the keyboard, releases what a client held
# when it goes, no Shift "wakeup" without a client (see the patch)
SRC_URI += " file://0003-HID-nonblocking-release-no-stray-shift.patch "
# the gadget script in place of obmc-ikvm's: each report descriptor in one
# write() to configfs, read back and compared (its echo -ne of the mouse
# descriptor, which has a 0x0a byte, came out of bash in two writes and
# configfs kept the last 14 bytes: no mouse on the host)
SRC_URI += " file://create_usbhid.sh "

# the video engine gives ~44 frames/s at 1920x1080; the default of 30 caps VNC lower
do_install_append() {
    sed -i "s|^ExecStart=/usr/bin/obmc-ikvm .*|& -f 60|" ${D}${systemd_system_unitdir}/start-ipkvm.service
    install -m 0755 ${WORKDIR}/create_usbhid.sh ${D}${bindir}/create_usbhid.sh
}
# no VNC client: wait 0.25 s, not one frame time (60 wakeups a second, ~4% CPU)
SRC_URI += " file://0004-idle-wait-without-client.patch "
# a client on the BMC itself (bmcweb's /kvm/0: the web session checked) needs no
# VNC password; port 5900 from the network still does
SRC_URI += " file://0005-no-VNC-password-from-the-BMC-itself.patch "
# the mode the engine detects set at open (G_FMT alone gave 640x480 left from a
# start without a signal); opened again for each new client and after buffers
# fail to queue: VNC stayed at 640x480 while the screen was 1920x1080
SRC_URI += " file://0006-the-platform-mode-at-open-reopen-for-a-new-client.patch "
# a resize found while no client watched stays pending for the first one (it was
# cleared: the screen kept 800x600 while the frames were 1920x1080)
SRC_URI += " file://0007-a-resize-found-without-clients-kept-for-the-first.patch "
