"""ROS Doctor diagnosis core.

Pure-Python rule engine shared by the Fetch.ai agent (agent.py) and the
offline tests. This module intentionally has NO uagents dependency so it
can be unit-tested anywhere.

The 13 rule categories live in rules.py, extracted from the ROS Doctor
web v0 (Merry Shipmas 2026). Matching mirrors the web version: every
pattern is tried case-insensitively, matched substrings are reported,
and results are sorted by severity (high first), then by hit count.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rules import RULES

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

_COMPILED = [
    (rule, [re.compile(p, re.IGNORECASE) for p in rule["patterns"]])
    for rule in RULES
]

# Generic troubleshooting checklist shown when no rule matches.
# Mirrors the web v0 fallback order: version -> distro -> source -> apt -> rosdep.
FALLBACK = {
    "en": {
        "title": "No known pattern matched — generic ROS troubleshooting checklist",
        "steps": [
            "Check your versions: `lsb_release -a`, `python3 --version`, and confirm the Ubuntu release matches your ROS distro (18.04→Melodic, 20.04→Noetic, 22.04→Humble, 24.04→Jazzy/Kilted).",
            "Confirm the environment is sourced in THIS terminal: `source /opt/ros/<distro>/setup.bash` (and your workspace `install/setup.bash` / `devel/setup.bash`).",
            "Refresh package metadata: `sudo apt update` and watch for 404 / GPG errors in the output.",
            "Re-run dependency resolution: `rosdep update && rosdep install --from-paths src --ignore-src -r -y`.",
            "Rebuild cleanly and capture the FIRST error line, not the last: `colcon build` (ROS 2) or `catkin_make` (ROS 1).",
            "Paste the first error block back to ROS Doctor — the first error is usually the real cause; later lines are fallout.",
        ],
    },
    "zh": {
        "title": "未命中已知规则 —— 通用 ROS 排查清单",
        "steps": [
            "先查版本：`lsb_release -a`、`python3 --version`，确认 Ubuntu 版本与 ROS 发行版对应（18.04→Melodic、20.04→Noetic、22.04→Humble、24.04→Jazzy/Kilted）。",
            "确认当前终端已 source 环境：`source /opt/ros/<distro>/setup.bash`（以及工作空间的 `install/setup.bash` / `devel/setup.bash`）。",
            "刷新软件源：`sudo apt update`，留意输出中的 404 / GPG 报错。",
            "重跑依赖解析：`rosdep update && rosdep install --from-paths src --ignore-src -r -y`。",
            "干净重建并抓住第一条报错（不是最后一条）：ROS 2 用 `colcon build`，ROS 1 用 `catkin_make`。",
            "把第一段报错再发给 ROS Doctor —— 第一条错误通常是真因，后面的多是连带反应。",
        ],
    },
}

LABELS = {
    "en": {
        "matched": "Matched",
        "cause": "Likely cause",
        "fixes": "Fix steps",
        "severity": {"high": "high", "medium": "medium", "low": "low"},
        "header": "ROS Doctor diagnosis",
        "llm_header": "Supplementary AI analysis (Nebius open model)",
        "empty": "Paste a ROS/ROS2 error message and I will diagnose it. "
                 "Example: an apt GPG error, a rosdep failure, a tf lookup exception.",
    },
    "zh": {
        "matched": "命中特征",
        "cause": "可能原因",
        "fixes": "修复步骤",
        "severity": {"high": "高", "medium": "中", "low": "低"},
        "header": "ROS Doctor 诊断结果",
        "llm_header": "AI 补充分析（Nebius 开放模型）",
        "empty": "把一段 ROS/ROS2 报错发给我，我来帮你诊断。比如 apt 的 GPG 错误、rosdep 失败、tf 变换异常。",
    },
}


@dataclass
class Match:
    rule_id: str
    severity: str
    hits: list[str] = field(default_factory=list)
    rule: dict = field(default_factory=dict)

    @property
    def hit_count(self) -> int:
        return len(self.hits)


@dataclass
class Diagnosis:
    matches: list[Match]
    text: str

    @property
    def fallback(self) -> bool:
        return not self.matches

    @property
    def needs_llm(self) -> bool:
        """True when rule confidence is low and an LLM supplement helps.

        No match at all, or a single weak (low-severity, one-pattern) hit.
        """
        if not self.matches:
            return True
        top = self.matches[0]
        return top.severity == "low" and top.hit_count == 1


def match_rules(text: str) -> list[Match]:
    """Return rule matches for `text`, most severe / most hits first."""
    matches: list[Match] = []
    if not text:
        return matches
    for rule, patterns in _COMPILED:
        hits: list[str] = []
        for pattern in patterns:
            m = pattern.search(text)
            if m:
                hits.append(m.group(0))
        if hits:
            matches.append(
                Match(rule_id=rule["id"], severity=rule["severity"],
                      hits=hits, rule=rule)
            )
    matches.sort(key=lambda m: (SEVERITY_ORDER[m.severity], -m.hit_count))
    return matches


def diagnose(text: str) -> Diagnosis:
    return Diagnosis(matches=match_rules(text or ""), text=text or "")


def detect_lang(text: str) -> str:
    """'zh' if the text contains CJK characters, else 'en'."""
    return "zh" if re.search(r"[\u4e00-\u9fff]", text or "") else "en"


def format_diagnosis(diag: Diagnosis, lang: str = "en",
                     llm_supplement: str | None = None) -> str:
    """Render a Diagnosis as chat-friendly Markdown."""
    lang = lang if lang in LABELS else "en"
    labels = LABELS[lang]

    if not diag.text.strip():
        return labels["empty"]

    lines: list[str] = [f"## {labels['header']}", ""]

    if diag.fallback:
        fb = FALLBACK[lang]
        lines.append(f"### {fb['title']}")
        lines.append("")
        for i, step in enumerate(fb["steps"], 1):
            lines.append(f"{i}. {step}")
    else:
        for match in diag.matches:
            loc = match.rule[lang]
            sev = labels["severity"][match.severity]
            lines.append(f"### {loc['title']}  [{sev}]")
            lines.append("")
            hits = "; ".join(f"`{h}`" for h in match.hits)
            lines.append(f"- **{labels['matched']}**: {hits}")
            lines.append(f"- **{labels['cause']}**: {loc['cause']}")
            lines.append(f"- **{labels['fixes']}**:")
            for i, fix in enumerate(loc["fixes"], 1):
                lines.append(f"  {i}. {fix['t']}")
                if fix.get("c"):
                    lines.append(f"     ```bash\n     {fix['c']}\n     ```")
            lines.append("")

    if llm_supplement:
        lines.append(f"### {labels['llm_header']}")
        lines.append("")
        lines.append(llm_supplement.strip())
        lines.append("")

    return "\n".join(lines).strip()
