"""Nebius Token Factory supplement for low-confidence diagnoses.

Used only when the rule engine has no (or only a weak) match AND a
NEBIUS_API_KEY is present in the environment. The key is read from the
environment only — never hard-code keys in source or commit them.

Nebius Token Factory exposes an OpenAI-compatible API, so we reuse the
`openai` client with a custom base_url.

Model note: DEFAULT_MODEL is a widely available open model on Token
Factory. Model availability changes — verify the exact model id in the
Nebius console (Token Factory -> Models) for your project and override
with the NEBIUS_MODEL environment variable if needed.
"""

from __future__ import annotations

import os

# OpenAI-compatible endpoint for Nebius Token Factory.
NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"

# Default open model. VERIFY against the models enabled for your Nebius
# project in the console; override via NEBIUS_MODEL env var.
DEFAULT_MODEL = "meta-llama/Llama-3.3-70B-Instruct"

SYSTEM_PROMPTS = {
    "en": (
        "You are ROS Doctor, an expert on ROS 1 / ROS 2 environment and "
        "runtime errors (apt/GPG issues, rosdep, catkin/colcon builds, tf, "
        "Gazebo, sourcing problems). Given an error message that a rule "
        "engine could not confidently classify, give: (1) the most likely "
        "cause, (2) numbered fix steps with exact shell commands, "
        "(3) one quick verification command. Be concise and specific. "
        "If the message is not about ROS, say so briefly."
    ),
    "zh": (
        "你是 ROS Doctor，精通 ROS 1 / ROS 2 的环境与运行报错（apt/GPG 问题、"
        "rosdep、catkin/colcon 构建、tf、Gazebo、source 问题）。给定一段规则引擎"
        "无法确信分类的报错，请给出：(1) 最可能的原因；(2) 带确切 shell 命令的"
        "编号修复步骤；(3) 一条快速验证命令。简洁、具体。如果报错与 ROS 无关，"
        "请简要说明。"
    ),
}


def get_api_key() -> str | None:
    return os.getenv("NEBIUS_API_KEY") or None


def get_model() -> str:
    return os.getenv("NEBIUS_MODEL") or DEFAULT_MODEL


def build_messages(error_text: str, rule_summary: str, lang: str = "en") -> list[dict]:
    """Pure request construction (unit-testable without network)."""
    lang = lang if lang in SYSTEM_PROMPTS else "en"
    user_parts = []
    if rule_summary:
        user_parts.append(f"Rule-engine summary: {rule_summary}")
    user_parts.append(f"Error message:\n```\n{error_text[:4000]}\n```")
    return [
        {"role": "system", "content": SYSTEM_PROMPTS[lang]},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


def build_client(api_key: str | None = None):
    """Create an OpenAI client pointed at Nebius Token Factory.

    Imported lazily so diagnose-only usage needs no third-party packages.
    """
    from openai import OpenAI

    key = api_key or get_api_key()
    if not key:
        raise RuntimeError(
            "NEBIUS_API_KEY is not set. Export it or put it in a .env file "
            "(never commit real keys)."
        )
    return OpenAI(base_url=NEBIUS_BASE_URL, api_key=key)


def supplementary_diagnosis(
    error_text: str,
    rule_summary: str = "",
    lang: str = "en",
    client=None,
    model: str | None = None,
) -> str | None:
    """Ask the Nebius open model for a supplementary diagnosis.

    Returns None when no API key is configured (and no client injected),
    so callers can fall back to rule-only output. `client` is injectable
    for offline tests with a mock.
    """
    if client is None:
        if not get_api_key():
            return None
        client = build_client()

    response = client.chat.completions.create(
        model=model or get_model(),
        messages=build_messages(error_text, rule_summary, lang),
        max_tokens=1024,
        temperature=0.2,
    )
    content = response.choices[0].message.content
    return str(content) if content else None
