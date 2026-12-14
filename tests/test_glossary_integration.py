"""Glossary × 3-model integration regressions: aliases normalisation,
aliases round-trip, empty-preset safety, keywords field gating & encoding."""
from __future__ import annotations

import httpx
import pytest
import yaml

from app.core.config import PresetManager
from app.services.mt_service import apply_glossary_aliases


# ------------------------------------------------------------ aliases logic

ITEMS = [
    {"source": "Cartethyia", "target": "卡提希娅",
     "aliases": ["Cartesia", "Kartethyia"]},
    {"source": "buff", "target": "加强", "aliases": ["buf"]},
    {"source": "Shorekeeper", "target": "守岸人", "aliases": ["Shore keeper"]},
    {"source": "音骸", "target": "声骸", "aliases": ["音塊", "おんがい"]},
    {"source": "LongName", "target": "长名", "aliases": ["LongNameExtra", "LongName"]},
]


def test_aliases_case_insensitive():
    out = apply_glossary_aliases("i pulled CARTESIA today", ITEMS)
    assert out == "i pulled Cartethyia today"


def test_aliases_word_boundary_no_false_hit():
    # buff 的别名 buf 不得伤 buffer；Cartesia 不得伤 Cartesian
    out = apply_glossary_aliases("check the buffer and Cartesian plane", ITEMS)
    assert out == "check the buffer and Cartesian plane"


def test_aliases_longest_first():
    out = apply_glossary_aliases("LongNameExtra here", ITEMS)
    assert out == "LongName here"  # 长别名先命中，不被短别名截断


def test_aliases_cjk_substring():
    out = apply_glossary_aliases("この音塊は強い", ITEMS)
    assert out == "この音骸は強い"


def test_aliases_missing_field_compat():
    old = [{"source": "rotate", "target": "转点"}]  # 无 aliases 字段
    assert apply_glossary_aliases("we rotate", old) == "we rotate"
    assert apply_glossary_aliases("", ITEMS) == ""
    assert apply_glossary_aliases("nothing", []) == "nothing"
    assert apply_glossary_aliases("nothing", None) == "nothing"


def test_aliases_multi_hit_one_pass():
    out = apply_glossary_aliases("Cartesia and Shore keeper and buf", ITEMS)
    assert out == "Cartethyia and Shorekeeper and buff"


# ------------------------------------------------------- presets round-trip

def test_aliases_roundtrip(tmp_path):
    pm = PresetManager(tmp_path)
    pm.save("t", [
        {"source": "Cartethyia", "target": "卡提希娅", "aliases": ["Cartesia", " "]},
        {"source": "rotate", "target": "转点"},
    ], [])
    raw = yaml.safe_load((tmp_path / "t.yaml").read_text(encoding="utf-8"))
    assert raw["glossary"][0]["aliases"] == ["Cartesia"]  # 空白别名剔除
    assert "aliases" not in raw["glossary"][1]            # 无别名不写空字段
    got = pm.get("t")["glossary"]
    assert got[0]["aliases"] == ["Cartesia"]
    assert got[1]["aliases"] == []                        # reload 补默认 []
    # 再保存（模拟编辑器）不丢 aliases
    pm.save("t", [dict(g) for g in got], [])
    assert pm.get("t")["glossary"][0]["aliases"] == ["Cartesia"]


def test_old_yaml_without_aliases_loads(tmp_path):
    (tmp_path / "old.yaml").write_text(yaml.safe_dump({
        "name": "old", "glossary": [{"source": "x", "target": "y"}],
        "asr_keywords": [],
    }, allow_unicode=True), encoding="utf-8")
    pm = PresetManager(tmp_path)
    assert pm.get("old")["glossary"][0]["aliases"] == []


# ------------------------------------------------------- empty-preset safety

def test_glossary_empty_preset_no_raise(config):
    from app.core.pipeline import LivePipeline
    from app.core.process_manager import ASRState

    class _P:
        asr_mode = "jp"
        asr_state = ASRState.READY
        mt_ready = True

    class _Presets:
        def exists(self, n): return False
        def names(self): return []
        def get(self, n): raise KeyError(n)

    async def publish(ev): pass

    pipe = LivePipeline(config, _P(), _Presets(), None, None, publish)
    pipe.preset_name = ""
    assert pipe._glossary() == []
    assert pipe._glossary_items() == []
    pipe.preset_name = "ghost"
    assert pipe._glossary() == []
    assert pipe._glossary_items() == []


# ------------------------------------------------- keywords field gating

def _fields(config, mode, preset):
    from app.services.asr_service import ASRService
    from app.core.config import PresetManager as PM

    class _P:
        _asr = type("E", (), {"base_url": "http://127.0.0.1:8081"})()

    svc = ASRService(config, _P(), PM())
    return svc._build_fields(config.asr_mode(mode), preset)


def test_haas_keywords_comma_string(config):
    assert list(config.asr["modes"].keys()) == ["jp", "en", "mix"]
    f = _fields(config, "jp", "wuwa_jp")
    assert "keywords[]" in f
    # 黑盒实测结论：必须是单个逗号分隔字符串，不能是列表
    assert isinstance(f["keywords[]"], str)
    assert "," in f["keywords[]"]
    assert f["language"] == "ja"
    assert "transcript_mode" not in f  # Haas 不接受


def test_cohere_never_keywords(config):
    for mode, lang in (("en", "en"), ("mix", "auto")):
        f = _fields(config, mode, "wuwa_jp")
        assert "keywords[]" not in f and "keywords" not in f
        assert f["language"] == lang
        assert f["transcript_mode"] == "clean"


def test_keywords_httpx_encoding_single_field(config):
    f = _fields(config, "jp", "wuwa_jp")
    req = httpx.Request("POST", "http://x/", data=f)
    body = req.content.decode()
    # 单字段（只出现一次 keywords%5B%5D=），值为逗号连接
    assert body.count("keywords%5B%5D=") == 1