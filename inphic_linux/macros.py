from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

MACRO_VERSION = 1
DEFAULT_CATEGORY = "默认"
STEP_FIELDS = ("Type", "Name", "Code", "Lang")


def macro_root() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "inphic-linux" / "macros"


def _safe_name(name: str, label: str) -> str:
    name = name.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError(f"{label}不能为空，也不能包含斜杠")
    return name


class MacroStore:
    """Small local macro library compatible with the original .mmf shape."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root else macro_root()

    def categories(self) -> list[str]:
        self.root.mkdir(parents=True, exist_ok=True)
        names = sorted(p.name for p in self.root.iterdir() if p.is_dir())
        return names or [DEFAULT_CATEGORY]

    def _category_dir(self, category: str, create: bool = False) -> Path:
        category = _safe_name(category, "宏组名称")
        path = self.root / category
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def macros(self, category: str) -> list[str]:
        path = self._category_dir(category)
        if not path.exists():
            return []
        return sorted(p.stem for p in path.glob("*.mmf") if p.is_file())

    def load(self, category: str, name: str) -> dict[str, Any]:
        path = self._category_dir(category) / f"{_safe_name(name, '宏名称')}.mmf"
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("宏文件格式错误")
        content = data.get("Content", [])
        if not isinstance(content, list):
            raise ValueError("宏步骤必须是数组")
        return data

    def save(self, category: str, name: str, content: list[dict[str, Any]]) -> Path:
        name = _safe_name(name, "宏名称")
        self._category_dir(category, create=True)
        clean: list[dict[str, str]] = []
        for i, step in enumerate(content, 1):
            typ = str(step.get("Type", "")).strip()
            code = str(step.get("Code", "")).strip()
            if not typ or not code:
                raise ValueError(f"第 {i} 个步骤缺少 Type 或 Code")
            clean.append({
                "Type": typ,
                "Name": str(step.get("Name", typ)),
                "Code": code,
                "Lang": str(step.get("Lang", "")),
            })
        path = self._category_dir(category) / f"{name}.mmf"
        data = {"Version": MACRO_VERSION, "Name": name, "Content": clean}
        tmp = path.with_suffix(".mmf.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent="\t") + "\n", encoding="utf-8")
        tmp.replace(path)
        return path

    def delete(self, category: str, name: str) -> None:
        path = self._category_dir(category) / f"{_safe_name(name, '宏名称')}.mmf"
        path.unlink()

    def export(self, category: str, name: str, destination: str | Path) -> Path:
        data = self.load(category, name)
        dst = Path(destination)
        dst.write_text(json.dumps(data, ensure_ascii=False, indent="\t") + "\n", encoding="utf-8")
        return dst

    def import_file(self, category: str, source: str | Path, name: str | None = None) -> Path:
        data = json.loads(Path(source).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("宏文件格式错误")
        content = data.get("Content", [])
        if not isinstance(content, list):
            raise ValueError("宏步骤必须是数组")
        return self.save(category, name or str(data.get("Name") or Path(source).stem), content)
