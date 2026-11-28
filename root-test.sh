#!/bin/sh
# Run with: sudo ./root-test.sh
# Minimal root scope: install the hidraw udev rule, refresh hidraw events,
# then run the read-only test report as the invoking desktop user.
set -eu
cd "$(dirname "$0")" || exit 1

if [ "$(id -u)" -ne 0 ]; then
    echo "请使用: sudo ./root-test.sh" >&2
    exit 1
fi

rule_src="inphic_linux/udev/70-inphic-v2.rules"
rule_dst="/etc/udev/rules.d/70-inphic-v2.rules"

echo "[1/3] install udev rule: $rule_dst"
install -m 0644 "$rule_src" "$rule_dst"

echo "[2/3] reload udev and trigger hidraw"
udevadm control --reload-rules
udevadm trigger --subsystem-match=hidraw --action=change || true
udevadm settle || true

echo "[3/3] run read-only report"
report="/tmp/inphic-test-report.txt"
rm -f "$report"
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    runuser -u "$SUDO_USER" -- env \
        XDG_SESSION_TYPE="${XDG_SESSION_TYPE:-}" \
        DISPLAY="${DISPLAY:-}" \
        WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-}" \
        XDG_CURRENT_DESKTOP="${XDG_CURRENT_DESKTOP:-}" \
        "$PWD/test-report.sh" "$report"
else
    ./test-report.sh "$report"
fi

chmod 0644 "$report" 2>/dev/null || true
echo
echo "报告已生成: $report"
echo "请把 $report 发给我。"
