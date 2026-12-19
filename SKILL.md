---
name: quota-reaper
description: Run a zero-dependency multi-agent AI swarm across free LLM tiers with automatic HTTP 429 hot-swapping, atomic RPM reservation, and delta context compression.
---

# QuotaReaper Skill

Use this skill whenever a task benefits from parallel specialist agents (`ARCHITECT`, `CODER`, `CRITIC` → `SYNTHESIZER`) without burning paid API credits or crashing on single-provider HTTP 429 rate limits.

## Execution

- **Live Swarm (Markdown report to stdout or file):**
  ```bash
  python3 quota_reaper.py "<clear technical goal>" --out result.md
