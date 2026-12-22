<p align="center">
  <img src="quota-banner.jpg" alt="QUOTA-REAPER Banner" width="100%" />
</p>

<p align="center">
  <img src="quota-demo.gif?v=2" alt="QuotaReaper Demo" width="100%" />
</p>

<h1 align="center">QUOTA-REAPER</h1>

<p align="center">
  <strong>Zero-dependency multi-agent AI swarm that harvests free LLM tiers, survives HTTP 429s mid-flight, and compresses context on handoff.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.9%2B-00e5ff?style=flat-square" alt="Python 3.9+" />
  <img src="https://img.shields.io/badge/dependencies-0-00e676?style=flat-square" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/OS-macOS%20%7C%20Linux%20%7C%20Windows-888888?style=flat-square" alt="Cross-Platform" />
  <img src="https://img.shields.io/badge/license-MIT-green?style=flat-square" alt="MIT License" />
</p>

---

## Why This Exists

Free-tier APIs (Gemini, Groq, OpenRouter, Cerebras) give you plenty of raw compute—until you run a multi-agent swarm and hit **HTTP 429 amnesia** or blow out a smaller model's context window.

**QuotaReaper** fixes that in a single stdlib-only Python file:

- **2-Phase Swarm:** `ARCHITECT`, `CODER`, and `CRITIC` run concurrently across different free tiers; `SYNTHESIZER` waits, ingests their compressed digest, and outputs one clean blueprint.
- **Atomic RPM Reservation:** Locks and reserves each provider's rate-limit slot *before* firing HTTP calls, stopping simultaneous workers from triggering self-inflicted 429s.
- **Retry-After Aware Hot-Swap:** Respects provider cooldown headers and migrates mid-task to the next available model with the largest context headroom.
- **Delta Context Compression:** Automatically shrinks middle turns into a compact `[STATE_DIGEST]` when routing to a smaller free-tier window.
- **Flicker-Free Live Dashboard:** Alternate-screen ANSI UI with real RSS memory telemetry (`resource.getrusage` on Unix/macOS).

---

## Quick Start

### 1. Watch the 4-second failover demo (no keys required)
```bash
python3 quota-reaper.py --demo
```


Part of the Reaper Suite
- [`bloat-reaper`](https://github.com/720-AB/bloat-reaper) — Anti-bloat diff guardrail
- [`quota-reaper`](https://github.com/720-AB/quota-reaper) — Free-tier LLM swarm & 429 hot-swapper
- [`ghost-reaper`](https://github.com/720-AB/ghost-reaper) — Orphaned module detector
- [`secret-reaper`](https://github.com/720-AB/secret-reaper) — Dual-engine secret scanner
- [`dep-reaper`](https://github.com/720-AB/dep-reaper) — Stdlib-replaceable & duplicate dependency auditor
- [`mock-reaper`](https://github.com/720-AB/mock-reaper) — Leftover mock/stub/lorem ipsum scanner

