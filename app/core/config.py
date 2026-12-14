"""Configuration loading (config.yaml + .env) and game preset management."""

from __future__ import annotations

import os
import re
import socket
import sys
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from app.core.glossary import CompiledPreset, compile_preset
from app.core.paths import APP_ROOT, RESOURCE_ROOT, static_dir, vad_model_path

PROJECT_ROOT = APP_ROOT

# 环境变量 -> 配置路径
ENV_OVERRIDES: dict[str, tuple[str, ...]] = {
    "LIVESUB_AUTH_TOKEN": ("server", "auth_token"),
    "LIVESUB_ASR_DEVICE": ("asr", "device"),
    "LIVESUB_ASR_MODEL_DIR": ("asr", "model_dir"),
    "LIVESUB_MT_MODEL": ("mt", "model"),
    "LIVESUB_SERVER_PORT": ("server", "port"),
    "LIVESUB_ASR_PORT": ("asr", "port"),
    "LIVESUB_MT_PORT": ("mt", "port"),
}

INT_PATHS = {("server", "port"), ("asr", "port"), ("mt", "port")}


class Section(dict):
    """dict with attribute access so config reads as cfg.asr.port."""

    def __getattr__(self, item: str) -> Any:
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc


def _to_section(value: Any) -> Any:
    if isinstance(value, dict):
        return Section({k: _to_section(v) for k, v in value.items()})
    return value


class Config:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = _to_section(data)

    def __getitem__(self, key: str) -> Section:
        return self._data[key]

    @property
    def server(self) -> Section:
        return self._data["server"]

    @property
    def asr(self) -> Section:
        return self._data["asr"]

    @property
    def mt(self) -> Section:
        return self._data["mt"]

    @property
    def audio(self) -> Section:
        return self._data["audio"]

    @property
    def ui(self) -> Section:
        return self._data["ui"]

    def resolve_path(self, value: str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path
        if path.parts and path.parts[0] == "app":
            # bundled read-only resource (static assets, VAD model)
            candidate = RESOURCE_ROOT / path
            if candidate.exists():
                return candidate
        return PROJECT_ROOT / path

    def asr_mode(self, name: str | None = None) -> Section:
        modes = self.asr["modes"]
        key = name or self.asr["mode"]
        if key not in modes:
            raise KeyError(f"unknown asr mode: {key}")
        return modes[key]


def load_config(path: Path | None = None) -> Config:
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    config_path = path or PROJECT_ROOT / "config.yaml"
    if not config_path.exists():
        config_path = PROJECT_ROOT / "config.example.yaml"
    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    for env_key, keys in ENV_OVERRIDES.items():
        raw = os.environ.get(env_key)
        if raw is None or raw == "":
            continue
        node = data
        for part in keys[:-1]:
            node = node.setdefault(part, {})
        node[keys[-1]] = int(raw) if keys in INT_PATHS else raw

    return Config(data)


def detect_lan_ip() -> str:
    override = os.environ.get("LIVESUB_LAN_IP")
    if override:
        return override
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        sock.close()


class PresetManager:
    def __init__(self, presets_dir: Path | None = None) -> None:
        self.dir = presets_dir or PROJECT_ROOT / "presets"
        self._cache: dict[str, Section] = {}
        self._compiled: dict[str, CompiledPreset] = {}
        self.reload()

    def reload(self) -> None:
        self._cache.clear()
        self._compiled.clear()
        for path in sorted(self.dir.glob("*.yaml")):
            with open(path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            raw.setdefault("name", path.stem)
            raw.setdefault("label", path.stem)
            raw.setdefault("asr_keywords", [])
            raw.setdefault("glossary", [])
            raw.setdefault("default_target_lang", "中文")
            # glossary[].aliases: optional list of mis-heard spellings that
            # normalise back to ``source`` (Cohere has no hotwords). Missing
            # field == [] — fully backward compatible with old YAML.
            for item in raw["glossary"]:
                if isinstance(item, dict):
                    item.setdefault("aliases", [])
            self._cache[raw["name"]] = _to_section(raw)
            self._compiled[raw["name"]] = compile_preset(raw)

    def compiled(self, name: str) -> CompiledPreset:
        if name not in self._compiled:
            raise KeyError(f"unknown preset: {name}")
        return self._compiled[name]

    def lint(self, name: str) -> list[dict[str, str]]:
        return [issue.to_dict() for issue in self.compiled(name).lint_issues]

    def names(self) -> list[str]:
        return list(self._cache)

    def list(self) -> list[dict[str, Any]]:
        return [
            {
                "name": p["name"],
                "label": p["label"],
                "description": p.get("description", ""),
                "keywords": len(p["asr_keywords"]),
                "terms": len(p["glossary"]),
                "lint_warnings": len(self._compiled[p["name"]].lint_issues)
                if p["name"] in self._compiled
                else 0,
            }
            for p in self._cache.values()
        ]

    def get(self, name: str) -> Section:
        if name not in self._cache:
            raise KeyError(f"unknown preset: {name}")
        return self._cache[name]

    def exists(self, name: str) -> bool:
        return name in self._cache

    def count(self) -> int:
        return len(self._cache)

    def delete(self, name: str) -> None:
        """Delete a preset file and hot-reload. Refuses the last preset."""
        if not self.SAFE_NAME.match(name):
            raise ValueError(f"非法预设名: {name!r}")
        if name not in self._cache:
            raise ValueError(f"未知预设: {name}")
        if len(self._cache) <= 1:
            raise ValueError("至少保留一个预设")
        path = self.dir / f"{name}.yaml"
        path.unlink(missing_ok=True)
        self.reload()

    # ------------------------------------------------------------- editing

    SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

    def save(self, name: str, glossary: list[dict], asr_keywords: list[str],
             label: str | None = None) -> Path:
        """Atomically write a preset and hot-reload the in-memory cache.

        Keeps every other metadata field of an existing preset untouched.
        Works in dev and frozen builds alike: ``self.dir`` is always the
        user-editable presets/ next to the exe (APP_ROOT), never _MEIPASS.
        """
        if not self.SAFE_NAME.match(name):
            raise ValueError(f"非法预设名: {name!r}（仅允许字母/数字/下划线/短横线）")
        path = self.dir / f"{name}.yaml"
        raw: dict[str, Any] = {}
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        raw["name"] = name
        if label:
            raw["label"] = label
        raw.setdefault("label", name)
        raw.setdefault("default_target_lang", "中文")
        raw["glossary"] = []
        for g in glossary:
            src = str(g.get("source", "")).strip()
            dst = str(g.get("target", "")).strip()
            if not src or not dst:
                continue
            entry: dict[str, Any] = {"source": src, "target": dst}
            aliases = [str(a).strip() for a in (g.get("aliases") or []) if str(a).strip()]
            if aliases:
                entry["aliases"] = aliases
            raw["glossary"].append(entry)
        raw["asr_keywords"] = [str(k).strip() for k in asr_keywords if str(k).strip()]

        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".yaml.tmp")
        tmp.write_text(
            yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
        self.reload()  # ASR keywords[] 与 MT glossary 都从这里读，下一句即生效
        return path
