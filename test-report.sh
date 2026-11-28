#!/bin/sh
# Read-only diagnostic report for INPHIC Linux.
# Usage: ./test-report.sh [output-file]
set -u
cd "$(dirname "$0")" || exit 1
out="${1:-test-report.txt}"

{
  echo "INPHIC Linux test report"
  echo "generated: $(date -Is)"
  echo "------------------------------------------------------------"
  echo "[system]"
  uname -a
  ( . /etc/os-release 2>/dev/null && printf 'distro: %s %s\n' "$PRETTY_NAME" "$VERSION_ID" )
  echo "session: XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-} DESKTOP=${XDG_CURRENT_DESKTOP:-} DISPLAY=${DISPLAY:-} WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-}"
  echo "user: $(id)"
  echo
  echo "[python / GTK]"
  python3 --version 2>&1
  python3 - <<'PY' 2>&1
try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk, Adw
    print("gtk:", Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())
    print("adw: ok")
except Exception as e:
    print("gtk/adw: ERROR", repr(e))
try:
    import cairo
    print("cairo: ok")
except Exception as e:
    print("cairo: ERROR", repr(e))
PY
  echo
  echo "[usb / hidraw]"
  if command -v lsusb >/dev/null 2>&1; then lsusb 2>&1 | grep -iE '32c2|OM6239|INPHIC' || echo "lsusb: no matching 32c2/OM6239 device"; else echo "lsusb: not installed"; fi
  echo
  echo "hidraw nodes:"
  ls -l /dev/hidraw* 2>&1 || true
  echo
  for h in /sys/class/hidraw/hidraw*; do
    [ -e "$h" ] || continue
    echo "--- $h ---"
    echo -n "dev: "; cat "$h/dev" 2>/dev/null || true
    echo "uevent:"
    cat "$h/device/uevent" 2>/dev/null || true
    echo "report_descriptor:"
    if [ -r "$h/device/report_descriptor" ]; then
      od -An -tx1 "$h/device/report_descriptor" | tr -s ' ' | head -c 1200
      echo
    else
      echo "not readable"
    fi
  done
  echo
  echo "[udev rule]"
  for f in /etc/udev/rules.d/70-inphic-v2.rules /usr/lib/udev/rules.d/70-inphic-v2.rules; do
    [ -e "$f" ] && { echo "found: $f"; cat "$f"; }
  done
  echo
  echo "[inphic-linux doctor]"
  if [ -x ./inphic-linux ]; then ./inphic-linux doctor 2>&1; else echo "missing ./inphic-linux"; fi
  echo
  echo "[inphic-linux info --raw]"
  if [ -x ./inphic-linux ]; then timeout 12 ./inphic-linux info --raw 2>&1; echo "exit=$?"; else echo "missing ./inphic-linux"; fi
  echo
  echo "[inphic-linux dpi-get --raw]"
  if [ -x ./inphic-linux ]; then timeout 12 ./inphic-linux dpi-get --raw 2>&1; echo "exit=$?"; else echo "missing ./inphic-linux"; fi
  echo
  echo "[inphic-linux buttons-get --json]"
  if [ -x ./inphic-linux ]; then timeout 15 ./inphic-linux buttons-get --json 2>&1; echo "exit=$?"; else echo "missing ./inphic-linux"; fi
  echo
  echo "[autostart]"
  if [ -x ./inphic-linux ]; then ./inphic-linux autostart status 2>&1; echo "exit=$?"; else echo "missing ./inphic-linux"; fi
  echo
  echo "[gui demo smoke]"
  echo "run manually: ./inphic-linux-gui --demo"
  echo "run hardware: ./inphic-linux-gui"
  echo "button page: ./inphic-linux-gui --demo --page buttons"
  echo "------------------------------------------------------------"
  echo "done"
} > "$out" 2>&1

printf 'report written: %s\n' "$out"
