#!/usr/bin/env python3
"""
QuotaReaper v1.2: Zero-dependency multi-agent AI swarm with seamless free-tier
429 failover, delta context compression, and a flicker-free ANSI dashboard.

Usage:
  python3 quota_reaper.py --demo
  python3 quota_reaper.py "Design a lock-free ring buffer in C++"
  python3 quota_reaper.py "Build a CLI task tracker" --out result.md
  python3 quota_reaper.py "Review auth flow" --json
"""
import argparse
import concurrent.futures
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import getpass
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

try:
    import resource
except ImportError:  # Windows fallback
    resource = None

# --- ANSI Control Sequences ---
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
GREEN = "\033[38;5;46m"
CYAN = "\033[38;5;51m"
YELLOW = "\033[38;5;226m"
RED = "\033[38;5;196m"
MAGENTA = "\033[38;5;201m"
ALT_SCREEN_ON = "\033[?1049h"
ALT_SCREEN_OFF = "\033[?1049l"
CURSOR_HOME = "\033[H"
CLEAR_EOL = "\033[K"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
BOX_WIDTH = 74


def visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def box_line(content: str, border_color: str = CYAN) -> str:
    pad = max(0, BOX_WIDTH - visible_len(content))
    return f"{BOLD}{border_color}║{RESET}{content}{' ' * pad}{BOLD}{border_color}║{RESET}"


def real_rss_mb() -> Optional[float]:
    """Returns actual resident set size (RAM) in MB on macOS/Linux, None on Windows."""
    if resource is None:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss / (1024 * 1024)
    return rss / 1024.0


@dataclass
class Provider:
    name: str
    base_url: str
    api_key_env: str
    model: str
    max_context_chars: int = 24000
    rpm_limit: int = 15
    cooldown_until: float = 0.0
    requests_made: int = 0
    tokens_used: int = 0
    hit_429_count: int = 0
    timestamps: List[float] = field(default_factory=list)

    def api_key(self) -> Optional[str]:
        if not self.api_key_env:
            return "local"
        return os.environ.get(self.api_key_env)

    def remaining_rpm(self, now: Optional[float] = None) -> int:
        ts = now if now is not None else time.time()
        self.timestamps = [t for t in self.timestamps if ts - t < 60]
        return max(0, self.rpm_limit - len(self.timestamps))

    def is_available(self, demo: bool = False, now: Optional[float] = None) -> bool:
        ts = now if now is not None else time.time()
        if not demo and not self.api_key():
            return False
        if ts < self.cooldown_until:
            return False
        return self.remaining_rpm(ts) > 0


@dataclass
class WorkerState:
    name: str
    role: str
    phase: int = 1
    status: str = "IDLE"         # IDLE | WAIT | RUNNING | 429_SWAP | DONE | ERROR
    provider: str = "-"
    tokens_in: int = 0
    tokens_saved: int = 0
    swaps: int = 0
    progress: float = 0.0
    preview: str = "Waiting..."
    output: str = ""


DEFAULT_PROVIDERS = [
    Provider(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        api_key_env="GEMINI_API_KEY",
        model="gemini-2.5-flash",
        max_context_chars=120000,
        rpm_limit=15,
    ),
    Provider(
        name="groq",
        base_url="https://api.groq.com/openai/v1/chat/completions",
        api_key_env="GROQ_API_KEY",
        model="llama-3.3-70b-versatile",
        max_context_chars=24000,
        rpm_limit=25,
    ),
    Provider(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1/chat/completions",
        api_key_env="OPENROUTER_API_KEY",
        model="meta-llama/llama-3.3-70b-instruct:free",
        max_context_chars=32000,
        rpm_limit=15,
    ),
    Provider(
        name="cerebras",
        base_url="https://api.cerebras.ai/v1/chat/completions",
        api_key_env="CEREBRAS_API_KEY",
        model="llama3.1-8b",
        max_context_chars=16000,
        rpm_limit=30,
    ),
]


def load_providers(config_path: Optional[str] = None) -> List[Provider]:
    path = config_path or os.environ.get("QUOTA_REAPER_CONFIG")
    if not path or not os.path.exists(path):
        return [Provider(**p.__dict__) for p in DEFAULT_PROVIDERS]
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return [Provider(**entry) for entry in raw]

def prompt_for_missing_keys(providers: List[Provider]) -> None:
    """Interactively prompt for free API keys if none are set in the environment."""
    if any(p.api_key() for p in providers if p.api_key_env):
        return  # At least one key is already exported

    print(f"{BOLD}{CYAN}No API keys detected in environment.{RESET}")
    print(f"{DIM}Paste any 1+ free keys below (hidden input, press Enter to skip):{RESET}\n")

    entered = 0
    for p in providers:
        if not p.api_key_env:
            continue
        key = getpass.getpass(f"  {p.name.upper():<12} ({p.api_key_env}): ").strip()
        if key:
            os.environ[p.api_key_env] = key
            entered += 1

    if entered == 0:
        print(f"\n{YELLOW}No keys entered — launching --demo mode instead.{RESET}")
        time.sleep(1.0)
        return
    print()


def compress_messages(
    messages: List[Dict[str, str]], max_chars: int
) -> Tuple[List[Dict[str, str]], int]:
    """Delta Context Compression: collapses whitespace & shrinks middle turns."""
    if not messages:
        return [], 0
    total = sum(len(m.get("content", "")) for m in messages)
    if total <= max_chars or len(messages) <= 2:
        return messages, 0

    system_msg = messages[0] if messages[0].get("role") == "system" else None
    latest_msg = messages[-1]
    middle = messages[1:-1] if system_msg else messages[:-1]

    digest = " | ".join(
        f"{m.get('role', 'msg')}: {' '.join(m.get('content', '').split())[:120]}"
        for m in middle
    )
    budget = max(200, max_chars // 4)
    summary_msg = {
        "role": "system",
        "content": f"[STATE_DIGEST]: {digest[:budget]}",
    }
    compressed = [summary_msg, latest_msg]
    if system_msg:
        compressed.insert(0, system_msg)

    new_total = sum(len(m.get("content", "")) for m in compressed)
    return compressed, max(0, total - new_total)


class QuotaReaperEngine:
    def __init__(self, providers: List[Provider], workers: List[WorkerState], demo: bool = False):
        self.providers = providers
        self.workers = workers
        self.demo = demo
        self.lock = threading.Lock()
        self.events: List[str] = []
        self.start_time = time.time()
        self.done = False

    def log_event(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        with self.lock:
            self.events.append(f"{DIM}{ts}{RESET} {msg}")
            self.events = self.events[-6:]

    def reserve_best_provider(self, payload_chars: int, exclude: set) -> Optional[Provider]:
        """Atomically selects AND reserves an RPM slot to prevent thundering-herd 429s."""
        now = time.time()
        with self.lock:
            candidates = [
                p for p in self.providers
                if p.is_available(demo=self.demo, now=now) and p.name not in exclude
            ]
            if not candidates:
                candidates = [p for p in self.providers if p.is_available(demo=self.demo, now=now)]
            if not candidates:
                return None
            fitting = [p for p in candidates if p.max_context_chars >= payload_chars]
            pool = fitting if fitting else candidates
            chosen = max(pool, key=lambda p: p.remaining_rpm(now))
            chosen.timestamps.append(now)
            return chosen

    def call_real_provider(self, provider: Provider, messages: List[Dict[str, str]]):
        compressed, saved_chars = compress_messages(messages, provider.max_context_chars)
        payload = {
            "model": provider.model,
            "messages": compressed,
            "temperature": 0.3,
        }
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "QuotaReaper/1.2",
        }
        key = provider.api_key()
        if key and key != "local":
            headers["Authorization"] = f"Bearer {key}"

        req = urllib.request.Request(
            provider.base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            with self.lock:
                provider.requests_made += 1
                used = data.get("usage", {}).get("total_tokens", 0)
                provider.tokens_used += used
            return data["choices"][0]["message"]["content"], used, saved_chars // 4

    def parse_retry_after(self, err: urllib.error.HTTPError, default_s: int = 30) -> int:
        val = err.headers.get("Retry-After") if err.headers else None
        if val and val.isdigit():
            return max(5, min(120, int(val)))
        return default_s

    def run_worker_demo(self, w: WorkerState, idx: int, wait_for: Optional[List[WorkerState]] = None) -> None:
        if wait_for:
            with self.lock:
                w.status = "WAIT"
                w.preview = "Waiting for Phase 1 digest..."
            while not all(pw.status == "DONE" for pw in wait_for):
                time.sleep(0.1)

        steps = (
            [
                "Ingesting compressed digest...",
                "Deduplicating overlapping specs...",
                "Synthesizing final blueprint.",
            ]
            if w.phase == 2
            else [
                "Parsing goal & constraints...",
                "Generating state digest...",
                "Executing parallel shard...",
                "Verifying edge cases...",
                "Ready for synthesis.",
            ]
        )

        prov = self.providers[idx % len(self.providers)]
        with self.lock:
            w.status = "RUNNING"
            w.provider = prov.name
            w.preview = steps[0]
        self.log_event(f"{CYAN}[{w.name}]{RESET} mounted → {BOLD}{prov.name}{RESET} ({prov.model})")

        for s_idx, step_text in enumerate(steps):
            time.sleep(random.uniform(0.35, 0.55))

            if s_idx == 2 and idx in (0, 2):
                with self.lock:
                    w.status = "429_SWAP"
                    w.swaps += 1
                    prov.hit_429_count += 1
                    prov.cooldown_until = time.time() + 10
                    saved = random.randint(480, 1240)
                    w.tokens_saved += saved
                    w.preview = f"429! Compressing -{saved} tok..."
                self.log_event(
                    f"{RED}⚡ 429 on {prov.name}{RESET} → {MAGENTA}compress(-{saved} tok){RESET} → swapping {w.name}"
                )
                time.sleep(0.55)
                next_prov = self.reserve_best_provider(4000, exclude={prov.name}) or self.providers[(idx + 1) % len(self.providers)]
                prov = next_prov
                with self.lock:
                    w.status = "RUNNING"
                    w.provider = prov.name
                    w.preview = f"Resumed on {prov.name}!"
                self.log_event(
                    f"{GREEN}✓ [{w.name}]{RESET} resumed on {BOLD}{prov.name}{RESET} (0 context lost)"
                )

            with self.lock:
                tok_chunk = random.randint(140, 290)
                w.tokens_in += tok_chunk
                prov.tokens_used += tok_chunk
                prov.requests_made += 1
                prov.timestamps.append(time.time())
                w.progress = (s_idx + 1) / len(steps)
                w.preview = step_text

        with self.lock:
            w.status = "DONE"
            w.progress = 1.0
            w.preview = "Done (0 dropped turns)."
            w.output = f"[DEMO] {w.name} completed cleanly via {w.provider}."
        self.log_event(f"{GREEN}★ [{w.name}]{RESET} DONE in {time.time() - self.start_time:.1f}s")

    def run_worker_real(self, w: WorkerState, task: str, wait_for: Optional[List[WorkerState]] = None) -> None:
        if wait_for:
            with self.lock:
                w.status = "WAIT"
                w.preview = "Waiting for Phase 1 digest..."
            while not all(pw.status in ("DONE", "ERROR") for pw in wait_for):
                time.sleep(0.15)
            digest_parts = [
                f"### {pw.name}\n{pw.output[:1200]}"
                for pw in wait_for
                if pw.output
            ]
            task = (
                f"{task}\n\nSynthesize these compressed worker outputs into one cohesive, zero-bloat final answer:\n"
                + "\n\n".join(digest_parts)
            )

        messages = [
            {"role": "system", "content": f"Role: {w.role}. Be concise, technical, zero bloat."},
            {"role": "user", "content": task},
        ]
        payload_chars = sum(len(m["content"]) for m in messages)
        failed_names: set = set()

        for attempt in range(len(self.providers) * 2):
            prov = self.reserve_best_provider(payload_chars, exclude=failed_names)
            if not prov:
                with self.lock:
                    w.status = "429_SWAP"
                    w.preview = "Waiting for free-tier cooldown..."
                time.sleep(2)
                failed_names.clear()
                continue

            with self.lock:
                w.status = "RUNNING"
                w.provider = prov.name
                w.progress = min(0.85, 0.25 + attempt * 0.15)
                w.preview = f"Calling {prov.model}..."
            self.log_event(f"{CYAN}[{w.name}]{RESET} routing → {BOLD}{prov.name}{RESET}")

            try:
                content, used, saved = self.call_real_provider(prov, messages)
                with self.lock:
                    w.tokens_in += used
                    w.tokens_saved += saved
                    w.status = "DONE"
                    w.progress = 1.0
                    w.output = content
                    w.preview = content.splitlines()[0][:30] if content else "Done"
                self.log_event(f"{GREEN}★ [{w.name}]{RESET} done via {prov.name} ({used} tok)")
                return
            except urllib.error.HTTPError as e:
                failed_names.add(prov.name)
                wait_s = self.parse_retry_after(e, 30 if e.code == 429 else 15)
                with self.lock:
                    w.swaps += 1
                    prov.cooldown_until = time.time() + wait_s
                    if e.code == 429:
                        prov.hit_429_count += 1
                    w.status = "429_SWAP"
                    w.preview = f"HTTP {e.code} -> hot-swapping..."
                self.log_event(f"{RED}⚡ HTTP {e.code} on {prov.name}{RESET} ({wait_s}s cd) → swapping {w.name}")
            except Exception as exc:
                failed_names.add(prov.name)
                with self.lock:
                    w.swaps += 1
                    prov.cooldown_until = time.time() + 15
                    w.status = "429_SWAP"
                    w.preview = "Net error -> swapping..."
                self.log_event(f"{YELLOW}! Error on {prov.name}{RESET}: {str(exc)[:28]}")

        with self.lock:
            w.status = "ERROR"
            w.preview = "No working free keys found"

    def render(self) -> str:
        elapsed = time.time() - self.start_time
        rss = real_rss_mb()
        rss_label = f"{rss:4.1f} MB" if rss is not None else "N/A"
        total_tok = sum(w.tokens_in for w in self.workers)
        total_saved = sum(w.tokens_saved for w in self.workers)
        total_swaps = sum(w.swaps for w in self.workers)
        mode_tag = f"{MAGENTA}DEMO{RESET}" if self.demo else f"{GREEN}LIVE{RESET}"

        top = f"{BOLD}{CYAN}╔{'═' * BOX_WIDTH}╗{RESET}"
        mid = f"{BOLD}{CYAN}╠{'═' * BOX_WIDTH}╣{RESET}"
        bot = f"{BOLD}{CYAN}╚{'═' * BOX_WIDTH}╝{RESET}"

        lines = [
            top,
            box_line(f"  {BOLD}QUOTA-REAPER v1.2{RESET}  │  {mode_tag}  │  RSS: {rss_label}  │  t={elapsed:4.1f}s"),
            mid,
            box_line(f"  {DIM}Tokens Used:{RESET} {BOLD}{total_tok:<6}{RESET}  {DIM}Saved:{RESET} {GREEN}{BOLD}{total_saved:<6}{RESET}  {DIM}429 Swaps:{RESET} {YELLOW}{BOLD}{total_swaps:<3}{RESET}"),
            bot,
            "",
            f"{BOLD}  WORKER        STATUS   PROVIDER      PROGRESS          ACTIVITY{RESET}",
            f"{DIM}  {'─' * 72}{RESET}",
        ]

        with self.lock:
            for w in self.workers:
                bar_len = 14
                filled = int(w.progress * bar_len)
                bar = f"{GREEN}{'█' * filled}{DIM}{'░' * (bar_len - filled)}{RESET}"
                badge_map = {
                    "RUNNING": f"{CYAN}RUN {RESET}",
                    "429_SWAP": f"{RED}SWAP{RESET}",
                    "DONE": f"{GREEN}DONE{RESET}",
                    "ERROR": f"{RED}ERR {RESET}",
                    "WAIT": f"{YELLOW}WAIT{RESET}",
                    "IDLE": f"{DIM}IDLE{RESET}",
                }
                st = badge_map.get(w.status, f"{DIM}IDLE{RESET}")
                lines.append(
                    f"  {BOLD}{w.name:<12}{RESET}  [{st}]  {w.provider:<12}  {bar}  {w.preview[:26]}"
                )

            lines.append("")
            lines.append(f"{BOLD}  PROVIDER POOL (FREE TIERS){RESET}")
            lines.append(f"{DIM}  {'─' * 72}{RESET}")
            for p in self.providers:
                cd = max(0, int(p.cooldown_until - time.time()))
                if cd > 0:
                    badge = f"{RED}COOL {cd:2d}s{RESET}"
                elif self.demo or p.api_key():
                    badge = f"{GREEN}READY   {RESET}"
                else:
                    badge = f"{DIM}NO KEY  {RESET}"
                lines.append(
                    f"  {p.name:<12}  {badge}  req={p.requests_made:<3}  429s={p.hit_429_count:<2}  tok={p.tokens_used:<6}  {DIM}{p.model}{RESET}"
                )

            lines.append("")
            lines.append(f"{BOLD}  LIVE HANDOFF LOG{RESET}")
            lines.append(f"{DIM}  {'─' * 72}{RESET}")
            for ev in self.events:
                lines.append(f"  {ev}")

        return "\n".join(line + CLEAR_EOL for line in lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="QuotaReaper: Free-tier AI Swarm Engine")
    parser.add_argument("goal", nargs="*", help="Task for the swarm")
    parser.add_argument("--demo", action="store_true", help="Run simulated 429 failover demo")
    parser.add_argument("--out", help="Write combined markdown output to file")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary (no UI)")
    parser.add_argument("--config", help="Path to custom providers JSON file (Ollama, vLLM, etc.)")
    args = parser.parse_args()

    goal = " ".join(args.goal) or "Design a low-latency task scheduler"
    providers = load_providers(args.config)
    if not args.demo and not args.json:
        prompt_for_missing_keys(providers)
        if not any(p.api_key() for p in providers if p.api_key_env):
            args.demo = True
    p1_workers = [
        WorkerState("ARCHITECT", "Minimal systems architect", phase=1),
        WorkerState("CODER", "Zero-bloat software engineer", phase=1),
        WorkerState("CRITIC", "Edge-case & security auditor", phase=1),
    ]
    synthesizer = WorkerState("SYNTHESIZER", "Chief editor combining worker outputs cleanly", phase=2)
    all_workers = p1_workers + [synthesizer]

    engine = QuotaReaperEngine(providers, all_workers, demo=args.demo)

    ui_thread = None
    if not args.json:
        sys.stdout.write(ALT_SCREEN_ON + HIDE_CURSOR + CURSOR_HOME)
        sys.stdout.flush()

        def ui_loop() -> None:
            while not engine.done:
                sys.stdout.write(CURSOR_HOME + engine.render() + "\n")
                sys.stdout.flush()
                time.sleep(0.10)
            sys.stdout.write(CURSOR_HOME + engine.render() + "\n")
            sys.stdout.flush()

        ui_thread = threading.Thread(target=ui_loop, daemon=True)
        ui_thread.start()

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(all_workers)) as ex:
            if args.demo:
                futs = [ex.submit(engine.run_worker_demo, w, i) for i, w in enumerate(p1_workers)]
                futs.append(ex.submit(engine.run_worker_demo, synthesizer, 3, p1_workers))
            else:
                futs = [ex.submit(engine.run_worker_real, w, goal) for w in p1_workers]
                futs.append(ex.submit(engine.run_worker_real, synthesizer, goal, p1_workers))
            concurrent.futures.wait(futs)
        if not args.json:
            time.sleep(0.6)
    finally:
        engine.done = True
        if ui_thread:
            ui_thread.join(timeout=1.0)
            sys.stdout.write(SHOW_CURSOR + ALT_SCREEN_OFF)
            sys.stdout.flush()

    elapsed = time.time() - engine.start_time
    total_saved = sum(w.tokens_saved for w in all_workers)
    total_swaps = sum(w.swaps for w in all_workers)
    rss = real_rss_mb()

    if args.json:
        print(json.dumps({
            "elapsed_s": round(elapsed, 2),
            "rss_mb": round(rss, 1) if rss is not None else None,
            "tokens_saved": total_saved,
            "swaps": total_swaps,
            "workers": {w.name: {"provider": w.provider, "status": w.status, "output": w.output} for w in all_workers},
        }, indent=2))
        return

    rss_txt = f"{rss:.1f} MB RSS" if rss is not None else "stdlib-only"
    print(f"{BOLD}{GREEN}⚡ QuotaReaper run complete{RESET} · {elapsed:.1f}s · {total_swaps} 429 hot-swaps · {total_saved} tokens saved · {rss_txt}")

    if not args.demo:
        report_parts = [f"## [{w.name} via {w.provider}]\n\n{w.output}\n" for w in all_workers if w.output]
        report = "\n".join(report_parts)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(report)
            print(f"Saved swarm report to {args.out}")
        elif report:
            print("\n" + report)


if __name__ == "__main__":
    main()
