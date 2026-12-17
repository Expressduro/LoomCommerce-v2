"""Layered, fixed-budget Prompt Assembler (Section 3.2 & 7.10)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import get_settings

PROMPTS_DIR = Path(__file__).resolve().parent


def estimate_tokens(text: str) -> int:
    """Fast deterministic token approximation (~1.33 tokens per word / 4 chars)."""
    if not text:
        return 0
    return max(len(text.split()) * 4 // 3, len(text) // 4)


def load_core_prompt(version: str = "core_v1") -> tuple[str, int]:
    path = PROMPTS_DIR / f"{version}.md"
    if not path.exists():
        path = PROMPTS_DIR / "core_v1.md"
    text = path.read_text(encoding="utf-8").strip()
    return text, estimate_tokens(text)


@dataclass
class AssembledPrompt:
    system_prompt: str
    prompt_version: str
    core_tokens: int
    knowledge_tokens: int
    rules_examples_tokens: int
    session_tokens: int
    total_tokens: int


def assemble_prompt(
    *,
    core_text: str | None = None,
    prompt_version: str = "core_v1",
    knowledge_items: list[dict[str, Any]] | None = None,
    behavior_rules: list[dict[str, Any]] | None = None,
    examples: list[dict[str, Any]] | None = None,
    session_state: dict[str, Any] | None = None,
    channel: str = "chat",
) -> AssembledPrompt:
    settings = get_settings()
    if core_text is None:
        core_text, core_tokens = load_core_prompt(prompt_version)
    else:
        core_tokens = estimate_tokens(core_text)

    if core_tokens > settings.core_prompt_token_cap:
        # Enforce hard cap on core prompt (Section 7.10)
        words = core_text.split()
        max_words = int(settings.core_prompt_token_cap * 0.75)
        core_text = " ".join(words[:max_words])
        core_tokens = estimate_tokens(core_text)

    # Layer 2: Retrieved knowledge (target <= 1,500 tokens)
    k_lines: list[str] = []
    k_tokens = 0
    for item in knowledge_items or []:
        scope_str = json.dumps(item.get("scope") or {}, ensure_ascii=False)
        line = f"[K:{item['id']}] ({item.get('type', 'policy')}, scope={scope_str}) {item['statement']}"
        if item.get("exceptions"):
            line += f" | Exceptions: {'; '.join(item['exceptions'])}"
        t = estimate_tokens(line)
        if k_tokens + t > settings.retrieved_knowledge_token_cap:
            break
        k_lines.append(line)
        k_tokens += t

    # Layer 3: Retrieved behaviour rules & worked examples (target <= 500 tokens)
    re_lines: list[str] = []
    re_tokens = 0
    for rule in behavior_rules or []:
        line = f"[R:{rule['id']}] {rule['instruction']}"
        t = estimate_tokens(line)
        if re_tokens + t > settings.retrieved_rules_examples_token_cap:
            break
        re_lines.append(line)
        re_tokens += t

    for ex in examples or []:
        line = f"[E:{ex['id']}] Q: {ex['input_text']} -> A: {ex['ideal_output']}"
        t = estimate_tokens(line)
        if re_tokens + t > settings.retrieved_rules_examples_token_cap:
            break
        re_lines.append(line)
        re_tokens += t

    # Layer 4: Bounded session state
    compact_state = {
        k: v
        for k, v in (session_state or {}).items()
        if k
        in {
            "selected_product_id",
            "selected_seller",
            "selected_category",
            "locale",
            "budget",
            "size_uk",
        }
        and v is not None
    }
    state_str = json.dumps(compact_state, ensure_ascii=False)
    s_tokens = estimate_tokens(state_str)

    sections = [
        core_text,
        f"<channel>{channel}</channel>",
        f"<session_state>{state_str}</session_state>",
        "<retrieved_knowledge>\n"
        + ("\n".join(k_lines) if k_lines else "None")
        + "\n</retrieved_knowledge>",
        "<behavior_rules_and_examples>\n"
        + ("\n".join(re_lines) if re_lines else "None")
        + "\n</behavior_rules_and_examples>",
    ]
    full_system = "\n\n".join(sections)
    return AssembledPrompt(
        system_prompt=full_system,
        prompt_version=prompt_version,
        core_tokens=core_tokens,
        knowledge_tokens=k_tokens,
        rules_examples_tokens=re_tokens,
        session_tokens=s_tokens,
        total_tokens=core_tokens + k_tokens + re_tokens + s_tokens,
    )
