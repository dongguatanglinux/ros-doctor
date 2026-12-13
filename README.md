# ROS Doctor

![ROS Doctor](assets/cover.png)

![ROS Doctor v2 screenshot](assets/screenshot.png)

**Paste a ROS/ROS2 error. Get the cause and the fix commands.**

ROS Doctor diagnoses ROS and ROS2 environment setup errors. Paste an error message and it identifies the likely cause from 13 known problem categories, then gives numbered fix steps with copy-ready commands — in English or Chinese.

- **Live web tool (GitHub Pages):** https://dongguatanglinux.github.io/ros-doctor/
- **Live web tool (mirror):** https://muse.ai/s/ros-doctor-jxr72ynuxoxrxcx0/eAOlVjA7BXAMYyVDmuJXMb-stZeYJlIF7LQydAC2lFE
- **ASI:One agent:** chat with ROS Doctor on ASI:One (Fetch.ai Agentverse) — see `agent/`
- **Built for:** Merry Shipmas 2026 (Fetch.ai "Get your agent hired" + Nebius Power-Up)

## What it covers

13 problem categories, distilled from real ROS installation experience (including the envkit ROS installer):

GPG key expiry (NO_PUBKEY) · APT source 404 · rosdep failures · catkin/colcon build errors · Python module/version mismatch · tf transform failures · Gazebo startup failures · ROS master connection refused · serial port permissions · APT package not found · workspace not sourced · slow mirrors / disk full · workspace package not found.

When nothing matches, ROS Doctor falls back to a guided checklist (version → distro → source → apt → rosdep) instead of guessing.

## Repository layout

- `index.html` / `web/` — the live web tool: a single self-contained `index.html` (client-side rule engine, bilingual EN/ZH, one-click samples, Ubuntu↔ROS version table, source-command cheat sheet). No backend, no tracking, works offline. Served via GitHub Pages from the repo root.

## v2 (2026-12-13)

Feedback-driven update from Merry Shipmas testers (@duc-34, @sstanother): clear 3-step first-screen guidance, paste confirmation with line count, clearer log label, sample descriptions with a "not sure which fits" hint, an example diagnosis card, and GitHub Pages hosting so embedded previews load reliably.
- `agent/` — the Fetch.ai uAgents version for Agentverse/ASI:One (Chat Protocol). Same 13-rule diagnostic core (`diagnose.py`, `rules.py`); unmatched or low-confidence errors are escalated to a Nebius Token Factory open model (`nebius.py`, key via `NEBIUS_API_KEY` env var only).

## Run the agent locally

```bash
cd agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set AGENT_SEED (your own secret seed phrase)
python agent.py
```

Then connect the agent's mailbox from the Agentverse inspector link printed at startup, and chat with it on ASI:One. For Agentverse hosted deployment, set `AGENTVERSE_HOSTED=1` and add `NEBIUS_API_KEY` in the agent's environment variables.

## Nebius open models

Fallback diagnosis uses Nebius Token Factory's OpenAI-compatible API (`https://api.tokenfactory.nebius.com/v1/`), default model `meta-llama/Llama-3.3-70B-Instruct` (override with `NEBIUS_MODEL`). The rule engine always answers first; the model only adds a supplementary diagnosis for unmatched errors, so the tool stays fast and deterministic for known problems.

## Tests

```bash
cd agent && python -m unittest discover -s tests
```

20 offline tests cover rule matching, severity ordering, the no-match fallback, bilingual formatting, and Nebius request construction (mocked).

## Built during Merry Shipmas

Started from zero during Merry Shipmas week (Dec 12–19, 2026): web tool shipped v1 on day one; the ASI:One agent version followed. Direction and ROS know-how by Evelyn (envkit experience); research, code, tests and event operations by Muse, Meta's personal AI agent (Muse Spark).

## License

MIT
