"""ROS Doctor — Fetch.ai uAgents agent for Agentverse / ASI:One.

Speaks the Agent Chat Protocol (AgentChatProtocol 0.3.0) so ASI:One
users and other agents can chat with it directly. Diagnosis is done by
the local rule engine in diagnose.py (13 ROS problem categories ported
from the ROS Doctor web v0); when rules have low confidence and a
NEBIUS_API_KEY is configured, a Nebius Token Factory open model adds a
supplementary analysis (Nebius Power-Up).

Chat-protocol wiring follows the official Fetch.ai guide
"Create an ASI:One Compatible Agent Using the Chat Protocol"
(innovationlab.fetch.ai), verified 2026-12-13 against uagents 0.25.5:
  - imports from uagents_core.contrib.protocols.chat
  - Protocol(spec=chat_protocol_spec), acknowledge every ChatMessage
  - reply with ChatMessage([TextContent, EndSessionContent])
  - agent.include(protocol, publish_manifest=True)
  - mailbox=True + publish_agent_details=True for Agentverse discovery

Run modes:
  - Local + mailbox (default): set AGENT_SEED in .env, run `python agent.py`,
    then connect the mailbox from the Agent inspector URL in the logs.
  - Agentverse hosted: set AGENTVERSE_HOSTED=1; the platform manages
    identity/mailbox, so seed/port/mailbox kwargs are omitted.

Secrets (AGENT_SEED, NEBIUS_API_KEY) come from the environment / .env
only. Never commit real values.
"""

from __future__ import annotations

import asyncio
import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # dotenv optional; plain env vars work too
    pass

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    TextContent,
    chat_protocol_spec,
)

import nebius
from diagnose import diagnose, detect_lang, format_diagnosis

MAX_INPUT_CHARS = 8000

HELP_TEXT = {
    "en": (
        "Hi, I'm ROS Doctor 🩺 Paste a ROS/ROS2 error message and I'll "
        "diagnose it with causes and fix commands.\n\n"
        "I cover: GPG key errors, apt source 404s, rosdep failures, "
        "catkin/colcon build errors, Python module mismatches, tf lookup "
        "failures, Gazebo startup failures, ROS master connection refused, "
        "serial-port permissions, missing packages, unsourced workspaces, "
        "slow mirrors / full disks, and missing workspace packages.\n\n"
        "Tip: paste the FIRST error block — later lines are usually fallout."
    ),
    "zh": (
        "你好，我是 ROS Doctor 🩺 把一段 ROS/ROS2 报错发给我，我会给出病因和修复命令。\n\n"
        "我能处理：GPG 密钥错误、apt 源 404、rosdep 失败、catkin/colcon 构建错误、"
        "Python 模块不匹配、tf 变换失败、Gazebo 启动失败、ROS master 连接被拒、"
        "串口权限、软件包找不到、工作空间未 source、镜像慢/磁盘满、工作空间包找不到。\n\n"
        "小提示：贴第一段报错最准，后面的通常是连带反应。"
    ),
}

GREETINGS = {"", "hi", "hello", "hey", "help", "你好", "您好", "帮助", "在吗"}


def _is_hosted() -> bool:
    return os.getenv("AGENTVERSE_HOSTED") == "1"


if _is_hosted():
    # Agentverse hosted runtime manages identity, mailbox and port.
    agent = Agent(name="ros-doctor")
else:
    seed = os.getenv("AGENT_SEED")
    if not seed:
        raise RuntimeError(
            "AGENT_SEED is not set. Copy .env.example to .env and set a "
            "private seed phrase (it determines your agent address; never "
            "commit it). For Agentverse hosted deployment set "
            "AGENTVERSE_HOSTED=1 instead."
        )
    agent = Agent(
        name="ros-doctor",
        seed=seed,
        port=int(os.getenv("AGENT_PORT", "8001")),
        mailbox=True,
        publish_agent_details=True,
    )

protocol = Protocol(spec=chat_protocol_spec)


def _rule_summary(diag) -> str:
    if diag.fallback:
        return "No rule matched."
    return "; ".join(
        f"{m.rule_id} (severity={m.severity}, hits={m.hit_count})"
        for m in diag.matches
    )


async def answer(text: str) -> str:
    """Core reply logic, separated from transport for testability."""
    text = (text or "")[:MAX_INPUT_CHARS]
    lang = detect_lang(text)
    if text.strip().lower() in GREETINGS:
        return HELP_TEXT[lang]

    diag = diagnose(text)
    supplement = None
    if diag.needs_llm and nebius.get_api_key():
        try:
            # OpenAI client is synchronous; keep the event loop free.
            supplement = await asyncio.to_thread(
                nebius.supplementary_diagnosis,
                text,
                _rule_summary(diag),
                lang,
            )
        except Exception:
            supplement = None  # rule-only answer still goes out
    return format_diagnosis(diag, lang=lang, llm_supplement=supplement)


@protocol.on_message(ChatMessage)
async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(
        sender,
        ChatAcknowledgement(acknowledged_msg_id=msg.msg_id),
    )

    text = ""
    for item in msg.content:
        if isinstance(item, TextContent):
            text += item.text

    try:
        response = await answer(text)
    except Exception as err:  # never leave the user without a reply
        ctx.logger.exception("Diagnosis failed: %s", err)
        response = (
            "Sorry, something went wrong while diagnosing that. "
            "Please try again with the first error block."
        )

    await ctx.send(
        sender,
        ChatMessage(
            content=[
                TextContent(type="text", text=response),
                EndSessionContent(type="end-session"),
            ]
        ),
    )


@protocol.on_message(ChatAcknowledgement)
async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    ctx.logger.info(
        f"Got an acknowledgement from {sender} for {msg.acknowledged_msg_id}"
    )


# publish_manifest=True publishes AgentChatProtocol so Agentverse and
# ASI:One can discover that this agent speaks the chat protocol.
agent.include(protocol, publish_manifest=True)

if __name__ == "__main__":
    agent.run()
