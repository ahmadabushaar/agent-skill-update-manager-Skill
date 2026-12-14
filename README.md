# Agent Skill Update Manager

Keeps your agent skills updated from their original source only, with backups, held risky changes and a check for skills that confuse the model.

![license](https://img.shields.io/badge/license-MIT-green) ![language](https://img.shields.io/badge/language-AR-orange) ![format](https://img.shields.io/badge/format-Agent%20Skill%20(SKILL.md)-blue) ![secrets](https://img.shields.io/badge/secrets-gitleaks%20scanned-brightgreen)

## What this is

An **Agent Skill**: a `SKILL.md` file with instructions, plus helper files (`references/`, `scripts/`, `assets/`). It follows the open [Agent Skills](https://agentskills.io) format, so it works with any AI agent or LLM, not one vendor. The agent loads it only when your request matches. The skill's instructions are written in Arabic; the agent answers in your language.

## Features

- Keeps a register of every installed skill and where it came from (its original source).
- Checks for updates daily from that original source only, never from look-alike copies.
- Backs up every skill before updating it, and holds risky changes (new scripts, network calls, permission changes) for your approval.
- Finds skills that overlap or confuse the agent, and reports them.

## Example prompts

Just ask in plain language, in any language. For example:

> I just installed a new skill from GitHub, register it

> Check all my skills for updates

> Which of my skills are conflicting with each other?

> Show me the last update report

## What you get

An update report: what was updated, what was held back and why, and which skills look broken or noisy.

> **Setup note:** Set `SKILL_KEEPER_ZIP_DIRS` to the folder(s) where you keep skill ZIPs.

## Install

**Any coding agent** (Claude Code, OpenAI Codex, Gemini CLI, Cursor, GitHub Copilot, Windsurf and more), one command:

```bash
npx skills add ahmadabushaar/agent-skill-update-manager-Skill
```

**Manually:** clone this repo into your agent's skills folder, for example:

```bash
git clone https://github.com/ahmadabushaar/agent-skill-update-manager-Skill.git ~/.claude/skills/skill-keeper   # Claude Code
git clone https://github.com/ahmadabushaar/agent-skill-update-manager-Skill.git .agents/skills/skill-keeper     # Codex and other agents (project folder)
```

**Claude.ai / Claude Desktop:** download this repo as ZIP and upload it under *Settings → Capabilities → Skills*.

**Any chat LLM** (ChatGPT, Gemini, Mistral, local models): paste `SKILL.md` into the system prompt or custom instructions, and attach the files from `references/` when the instructions point to them.

## Before you run it

This skill includes scripts in `scripts/`. Read them before use, like any code you download. See [SECURITY.md](SECURITY.md).

## Works well with

- [ai-model-router-token-saver-Skill](https://github.com/ahmadabushaar/ai-model-router-token-saver-Skill)

## License

MIT.

<div dir="rtl">

## بالعربي

بتسجّل مصدر كل سكل، وبتحدّث السكلز كل يوم من مصدرها الأصلي بس، مع نسخة احتياط، وبتوقف التحديثات الخطرة لحتى توافق.

هاي سكل (Agent Skill) بتشتغل مع أي وكيل ذكاء اصطناعي أو أي LLM، مو بس Claude. ركّبها بأمر واحد: `npx skills add ahmadabushaar/agent-skill-update-manager-Skill`، أو انسخ محتوى `SKILL.md` كتعليمات للموديل اللي بتستعملو.

</div>

---

Made by [@ahmadabushaar](https://github.com/ahmadabushaar). More skills: see my profile.
