from __future__ import annotations

import os
import shutil
from pathlib import Path


APP_ID = "io.github.inphic.linux"


class AutostartManager:
    """Manage the XDG desktop autostart entry for the GTK panel."""

    def __init__(
        self,
        config_home: str | os.PathLike[str] | None = None,
        exec_path: str | os.PathLike[str] | None = None,
    ):
        if config_home is None:
            xdg_config = os.environ.get("XDG_CONFIG_HOME")
            config_home = Path(xdg_config) if xdg_config else Path.home() / ".config"
        self.config_home = Path(config_home)
        self.path = self.config_home / "autostart" / f"{APP_ID}.desktop"
        if exec_path is None:
            installed = Path.home() / ".local" / "bin" / "inphic-linux-gui"
            discovered = shutil.which("inphic-linux-gui")
            exec_path = installed if installed.exists() else (discovered or installed)
        self.exec_path = Path(exec_path)

    def is_enabled(self) -> bool:
        # A missing file means the default-on state has not been materialized
        # yet (for example when running directly from the source tree).
        if not self.path.exists():
            return True
        values: dict[str, str] = {}
        try:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip()
        except OSError:
            return False
        if values.get("Hidden", "").lower() == "true":
            return False
        if values.get("X-GNOME-Autostart-enabled", "true").lower() == "false":
            return False
        return True

    def set_enabled(self, enabled: bool) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = self._desktop_entry(bool(enabled))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        os.chmod(tmp, 0o644)
        tmp.replace(self.path)
        return self.path

    def ensure_default_enabled(self) -> bool:
        if self.path.exists():
            return self.is_enabled()
        self.set_enabled(True)
        return True

    def _desktop_entry(self, enabled: bool) -> str:
        exec_value = self._quote_exec(self.exec_path)
        lines = [
            "[Desktop Entry]",
            "Type=Application",
            "Name=INPHIC 控制面板",
            "Name[en]=INPHIC Control Panel",
            "Comment=登录桌面后自动打开 INPHIC 控制面板",
            "Comment[en]=Open the INPHIC control panel after desktop login",
            f"Exec={exec_value}",
            f"Icon={APP_ID}",
            "Terminal=false",
            "StartupNotify=false",
            "NoDisplay=true",
            "X-GNOME-Autostart-Delay=3",
            f"X-GNOME-Autostart-enabled={'true' if enabled else 'false'}",
        ]
        if not enabled:
            lines.append("Hidden=true")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _quote_exec(path: Path) -> str:
        value = str(path)
        if any(ch.isspace() for ch in value):
            value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
        return value
