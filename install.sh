#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
dest="${HOME}/.local/share/inphic-linux"
bindir="${HOME}/.local/bin"

mkdir -p "$dest" "$bindir"
rm -rf "$dest/inphic_linux"
cp -R "$here/inphic_linux" "$dest/"
cp "$here/README.md" "$dest/"
cp "$here/PROTOCOL.md" "$dest/"
if [ -d "$here/docs" ]; then cp -R "$here/docs" "$dest/"; fi
cat > "$bindir/inphic-linux" <<WRAPPER
#!/bin/sh
PYTHONPATH="$dest\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m inphic_linux "\$@"
WRAPPER
cat > "$bindir/inphic-linux-gui" <<WRAPPER
#!/bin/sh
PYTHONPATH="$dest\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m inphic_linux.gui "\$@"
WRAPPER
chmod 755 "$bindir/inphic-linux" "$bindir/inphic-linux-gui"
mkdir -p "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"
sed -e "s|^Exec=.*|Exec=$bindir/inphic-linux-gui|" -e "s|^TryExec=.*|TryExec=$bindir/inphic-linux-gui|" "$here/inphic_linux/io.github.inphic.linux.desktop" > "$HOME/.local/share/applications/io.github.inphic.linux.desktop"
cp "$here/inphic_linux/assets/icon.png" "$HOME/.local/share/icons/hicolor/256x256/apps/io.github.inphic.linux.png"
autostart_dir="$HOME/.config/autostart"
autostart_file="$autostart_dir/io.github.inphic.linux.desktop"
mkdir -p "$autostart_dir"
if [ ! -e "$autostart_file" ] || ! grep -q '^Hidden=true' "$autostart_file"; then
  cat > "$autostart_file" <<AUTOSTART
[Desktop Entry]
Type=Application
Name=INPHIC 控制面板
Name[en]=INPHIC Control Panel
Comment=登录桌面后自动打开 INPHIC 控制面板
Comment[en]=Open the INPHIC control panel after desktop login
Exec="$bindir/inphic-linux-gui"
Icon=io.github.inphic.linux
Terminal=false
StartupNotify=false
NoDisplay=true
X-GNOME-Autostart-Delay=3
X-GNOME-Autostart-enabled=true
AUTOSTART
  chmod 644 "$autostart_file"
fi
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
printf 'installed: %s\n' "$bindir/inphic-linux"
printf 'installed: %s\n' "$bindir/inphic-linux-gui"
printf 'desktop entry: %s\n' "$HOME/.local/share/applications/io.github.inphic.linux.desktop"
printf 'autostart entry: %s\n' "$autostart_file"
printf 'run: inphic-linux doctor\n'
printf 'gui: inphic-linux-gui\n'
printf '\nudev rule (needs root):\n'
printf '  sudo cp %s/inphic_linux/udev/70-inphic-v2.rules /etc/udev/rules.d/\n' "$here"
printf '  sudo udevadm control --reload-rules && sudo udevadm trigger\n'
