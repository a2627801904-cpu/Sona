"""Precompiled terminology, alias normalization, Haas keyword expansion & linting."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

MAX_GLOSSARY_TERMS = 16

_KANA_ONLY = re.compile(r"^[\u3040-\u30ff]+$")
_HAS_KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_HAS_HAN = re.compile(r"[\u4e00-\u9fff]")


def _looks_chinese(text: str) -> bool:
    return not _HAS_KANA.search(text) and bool(_HAS_HAN.search(text))


def _is_chinese_target(target_lang: str) -> bool:
    return target_lang.strip().lower() in {"中文", "zh", "zh-cn", "chinese", "简体中文"}


@dataclass(frozen=True)
class LintIssue:
    """Static diagnostic warning/error for a preset's terminology rules."""

    level: str  # "warn" | "error"
    code: str   # "orphan_keyword" | "short_reading" | "short_alias" | "dup_source"
    item: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "level": self.level,
            "code": self.code,
            "item": self.item,
            "message": self.message,
        }


def expand_haas_keywords(asr_keywords: Iterable[str]) -> str:
    """Expand ``写法=读音1,读音2`` into speech.cpp's single comma-separated field."""
    keywords: list[str] = []
    for raw in asr_keywords or ():
        k = str(raw).strip()
        if not k:
            continue
        if "=" in k:
            left, readings = k.split("=", 1)
            left = left.strip()
            for r in readings.split(","):
                r = r.strip()
                if r:
                    keywords.append(f"{left}={r}")
        else:
            keywords.append(k)
    return ",".join(keywords)


def lint_preset(glossary: Iterable[Any], asr_keywords: Iterable[str]) -> list[LintIssue]:
    """Validate glossary & Haas keywords without blocking user edits."""
    issues: list[LintIssue] = []
    seen_sources: dict[str, str] = {}
    sources_exact: set[str] = set()

    for item in glossary or ():
        if not isinstance(item, dict):
            continue
        src = str(item.get("source", "")).strip()
        if not src:
            continue
        sources_exact.add(src)
        key = src.lower() if src.isascii() else src
        if key in seen_sources:
            issues.append(
                LintIssue(
                    level="warn",
                    code="dup_source",
                    item=src,
                    message=f"重复原文术语：{src}",
                )
            )
        else:
            seen_sources[key] = src

        for raw_alias in item.get("aliases") or ():
            alias = str(raw_alias).strip()
            if alias and alias.isascii() and len(alias) <= 3:
                issues.append(
                    LintIssue(
                        level="warn",
                        code="short_alias",
                        item=alias,
                        message=f"短英文别名 {alias!r} (≤3 字母) 容易误替换常见词",
                    )
                )

    for raw_kw in asr_keywords or ():
        kw = str(raw_kw).strip()
        if not kw:
            continue
        if "=" in kw:
            left, readings = kw.split("=", 1)
            left = left.strip()
            if left and left not in sources_exact:
                issues.append(
                    LintIssue(
                        level="warn",
                        code="orphan_keyword",
                        item=kw,
                        message=f"读音写法「{left}」未出现在翻译术语表 source 中",
                    )
                )
            for r in readings.split(","):
                r = r.strip()
                if r and _KANA_ONLY.match(r) and len(r) <= 2:
                    issues.append(
                        LintIssue(
                            level="warn",
                            code="short_reading",
                            item=kw,
                            message=f"短假名读音「{r}」(≤2 字) 在 Haas 中易与日常词撞车",
                        )
                    )
        else:
            if kw not in sources_exact:
                issues.append(
                    LintIssue(
                        level="warn",
                        code="orphan_keyword",
                        item=kw,
                        message=f"热词「{kw}」未出现在翻译术语表 source 中",
                    )
                )
            if _KANA_ONLY.match(kw) and len(kw) <= 2:
                issues.append(
                    LintIssue(
                        level="warn",
                        code="short_reading",
                        item=kw,
                        message=f"短假名热词「{kw}」(≤2 字) 易与日常词撞车",
                    )
                )

    return issues


class CompiledPreset:
    """Pre-compiled regex & keyword representation for zero-compile hot path."""

    def __init__(
        self,
        name: str,
        haas_keywords_str: str,
        glossary_pairs: tuple[tuple[str, str], ...],
        alias_rules: tuple[tuple[re.Pattern[str], str], ...],
        term_rules: tuple[tuple[str, str, re.Pattern[str] | None, str, bool], ...],
        lint_issues: tuple[LintIssue, ...],
    ) -> None:
        self.name = name
        self.haas_keywords_str = haas_keywords_str
        self.glossary_pairs = glossary_pairs
        self._alias_rules = alias_rules
        self._term_rules = term_rules
        self.lint_issues = lint_issues

    def apply_aliases(self, text: str) -> str:
        """Rewrite mis-heard aliases back to canonical ``source`` using compiled regexes."""
        if not text or not self._alias_rules:
            return text
        spans: list[tuple[int, int, str]] = []
        for pattern, source in self._alias_rules:
            for m in pattern.finditer(text):
                s, e = m.span()
                if any(not (e <= s0 or s >= e0) for s0, e0, _ in spans):
                    continue
                spans.append((s, e, source))
        if not spans:
            return text
        spans.sort(key=lambda t: t[0])
        out: list[str] = []
        pos = 0
        for s, e, source in spans:
            out.append(text[pos:s])
            out.append(source)
            pos = e
        out.append(text[pos:])
        return "".join(out)

    def filter_terms(
        self,
        text: str,
        target_lang: str = "",
        max_terms: int = MAX_GLOSSARY_TERMS,
    ) -> list[tuple[str, str]]:
        """Filter matching glossary terms using precompiled patterns."""
        if not text or not self._term_rules:
            return []
        lowered = text.lower()
        want_chinese = _is_chinese_target(target_lang) if target_lang else True
        matched: list[tuple[str, str]] = []
        for src, dst, pattern, lowered_src, dst_is_zh in self._term_rules:
            if pattern is not None:
                if pattern.search(lowered) is None:
                    continue
            elif lowered_src not in lowered:
                continue
            if not want_chinese and dst_is_zh:
                continue
            matched.append((src, dst))
            if len(matched) >= max_terms:
                break
        return matched


def compile_preset(raw: dict[str, Any]) -> CompiledPreset:
    """Build a ``CompiledPreset`` once during preset load or save."""
    name = str(raw.get("name", ""))
    glossary = raw.get("glossary") or []
    asr_keywords = raw.get("asr_keywords") or []

    haas_keywords_str = expand_haas_keywords(asr_keywords)

    pairs: list[tuple[str, str]] = []
    alias_pairs: list[tuple[str, str]] = []
    term_rules: list[tuple[str, str, re.Pattern[str] | None, str, bool]] = []

    for item in glossary:
        if not isinstance(item, dict):
            continue
        src = str(item.get("source", "")).strip()
        dst = str(item.get("target", "")).strip()
        if not src or not dst:
            continue
        pairs.append((src, dst))
        lowered_src = src.lower()
        pattern = (
            re.compile(r"(?<![0-9a-z])" + re.escape(lowered_src) + r"(?![0-9a-z])")
            if lowered_src.isascii()
            else None
        )
        term_rules.append((src, dst, pattern, lowered_src, _looks_chinese(dst)))

        for raw_alias in item.get("aliases") or ():
            alias = str(raw_alias).strip()
            if alias and alias != src:
                alias_pairs.append((alias, src))

    alias_pairs.sort(key=lambda p: len(p[0]), reverse=True)
    compiled_aliases: list[tuple[re.Pattern[str], str]] = []
    for alias, src in alias_pairs:
        if alias.isascii():
            pat = re.compile(
                r"(?<![0-9a-z])" + re.escape(alias) + r"(?![0-9a-z])",
                re.IGNORECASE,
            )
        else:
            pat = re.compile(re.escape(alias))
        compiled_aliases.append((pat, src))

    issues = tuple(lint_preset(glossary, asr_keywords))
    return CompiledPreset(
        name=name,
        haas_keywords_str=haas_keywords_str,
        glossary_pairs=tuple(pairs),
        alias_rules=tuple(compiled_aliases),
        term_rules=tuple(term_rules),
        lint_issues=issues,
    )


_ALIAS_SPLIT_RE = re.compile(r"[,，]")


def merge_quick_term(
    glossary: list[dict[str, Any]],
    asr_keywords: list[str],
    source: str,
    target: str,
    alias: str | None = None,
    asr_keyword: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Merge or append one terminology rule (+ optional aliases & Haas keyword)."""
    src = source.strip()
    dst = target.strip()
    if not src or not dst:
        raise ValueError("原文术语和中文译文均不能为空")

    new_aliases = [
        a.strip()
        for a in _ALIAS_SPLIT_RE.split(alias or "")
        if a.strip() and a.strip() != src
    ]

    out_glossary: list[dict[str, Any]] = []
    merged = False
    src_key = src.lower() if src.isascii() else src
    for item in glossary:
        cur_src = str(item.get("source", "")).strip()
        cur_dst = str(item.get("target", "")).strip()
        cur_aliases = [str(a).strip() for a in (item.get("aliases") or []) if str(a).strip()]
        cur_key = cur_src.lower() if cur_src.isascii() else cur_src
        if not merged and cur_key == src_key:
            merged = True
            seen = {a.lower() if a.isascii() else a for a in cur_aliases}
            for a in new_aliases:
                ak = a.lower() if a.isascii() else a
                if ak not in seen:
                    cur_aliases.append(a)
                    seen.add(ak)
            entry: dict[str, Any] = {"source": cur_src, "target": dst}
            if cur_aliases:
                entry["aliases"] = cur_aliases
            out_glossary.append(entry)
        else:
            entry = {"source": cur_src, "target": cur_dst}
            if cur_aliases:
                entry["aliases"] = cur_aliases
            out_glossary.append(entry)

    if not merged:
        entry = {"source": src, "target": dst}
        if new_aliases:
            entry["aliases"] = new_aliases
        out_glossary.append(entry)

    out_keywords = [str(k).strip() for k in asr_keywords if str(k).strip()]
    kw = (asr_keyword or "").strip()
    if kw and kw not in out_keywords:
        out_keywords.append(kw)

    return out_glossary, out_keywords
