# NetworkProtocol SSH: OpenSSH's sshd.socket (it looked for dropbear: false);
# EventLog ClearLog: success without an rsyslog to reload (was 500)
FILESEXTRAPATHS_prepend := "${THISDIR}/${PN}:"
SRC_URI += " file://0001-NetworkProtocol-SSH-from-sshd.socket-ClearLog-without-rsyslog.patch "
# Chassis Sensors/Thermal/Power: all of D-Bus's sensors (one board, its
# sensors come and go with the platform power), not 404
SRC_URI += " file://0002-Chassis-sensors-every-sensor-without-an-all_sensors-association.patch "
# GET /reimu/metrics (Login): reimu-hwmon's Metrics for Prometheus, as text
SRC_URI += " file://0003-reimu-metrics-for-Prometheus.patch "
# OpenSSL 3: the RSA_/EC_KEY_ calls of its certificate code are deprecated
# there, not gone; the build has -Werror (no behaviour change)
CXXFLAGS_append = " -Wno-error=deprecated-declarations"
# /reimu/kvm: the direct KVM stream (reimu-kvm) through the web UI's own port;
# each websocket message written with its own kind (text or binary)
SRC_URI += " file://0004-reimu-kvm-stream-through-the-web-UI-port.patch "
# /kvm/0 connects to obmc-ikvm from 127.0.0.2: no VNC password for it (the web
# session checked), an SSH tunnel (127.0.0.1) still asked for one
SRC_URI += " file://0005-kvm-the-web-UI-VNC-from-127.0.0.2.patch "
