from __future__ import annotations

import json
from typing import Any


def estimated_tokens(messages: list[dict[str, Any]]) -> int:
    return max(1, len(json.dumps(messages, ensure_ascii=False)) // 4)


class ContextManager:
    def __init__(self, max_tokens: int, reserve_tokens: int = 2048) -> None:
        self.max_tokens = max_tokens
        self.reserve_tokens = min(reserve_tokens, max_tokens // 2)

    def needs_compaction(self, messages: list[dict[str, Any]], tool_tokens: int = 0) -> bool:
        return estimated_tokens(messages) + tool_tokens > self.max_tokens - self.reserve_tokens

    def compact(self, messages: list[dict[str, Any]], tool_tokens: int = 0) -> list[dict[str, Any]]:
        """Retain policy, task/criteria and recent errors; token counts are estimates."""
        system = [item for item in messages if item.get("role") == "system"
                  and not str(item.get('content', '')).startswith('Earlier transcript was compacted.')]
        users = [m for m in messages if m.get("role") == "user"]
        original_objective = users[:1]
        for marker in ("OBJECTIVE\n", "FOLLOW-UP\n", "STEERING", "ROLLBACK after failed validation"):
            item = next((m for m in reversed(users) if str(m.get("content", "")).startswith(marker)), None)
            if item and item not in original_objective:
                original_objective.append(item)
        objective = []
        for item in original_objective:
            text, tree, rest = str(item.get("content", "")).partition("\n\nCURRENT PROJECT TREE\n")
            if tree:
                text += "\n\nProject tree omitted during compaction.\n" + rest.partition("\n\n")[2]
            objective.append({**item, "content": text})
        tail = messages[-12:]
        recent_error = next((item for item in reversed(users) if item not in original_objective
                             and any(marker in str(item.get("content", "")) for marker in
                                     ("VALIDATION FAILED", "REVIEW FINDINGS", "CHECKPOINT FAILED",
                                      '"mode": "REPAIR"'))), None)
        # Never retain an orphan tool result or an assistant tool call without its result.
        call_ids = {str(call.get("id")) for item in tail for call in item.get("tool_calls", [])
                    if isinstance(call, dict)}
        result_ids = {str(item.get("tool_call_id")) for item in tail if item.get("role") == "tool"}
        paired = call_ids & result_ids
        clean: list[dict[str, Any]] = []
        for item in tail:
            if item.get("role") == "tool" and str(item.get("tool_call_id")) not in paired:
                continue
            if item.get("tool_calls"):
                kept = [call for call in item["tool_calls"] if str(call.get("id")) in paired]
                if not kept and not item.get("content"):
                    continue
                item = {**item, "tool_calls": kept}
            clean.append(item)
        summary = {"role": "system", "content": (
            "Earlier transcript was compacted. Preserve the original objective and acceptance criteria. "
            "Continue from the current repository state; inspect files before editing and resolve the latest validation evidence."
        )}
        # Keep system policy, project context and skill bodies. Evict a tool
        # call and ALL of its results together, never individual messages.
        clean = [m for m in clean if m.get("role") != "system" and m not in original_objective and m != recent_error]
        groups: list[list[dict[str, Any]]] = []
        for item in clean:
            if item.get('role') == 'tool' and groups and groups[-1][0].get('tool_calls'):
                groups[-1].append(item)
            else:
                groups.append([item])
        fixed = system + objective + [summary]
        if recent_error is not None:
            fixed.append({**recent_error, "content": str(recent_error.get("content", ""))[:2400]})
        while groups and estimated_tokens(fixed + [m for g in groups for m in g]) + tool_tokens > self.max_tokens - self.reserve_tokens:
            if len(groups) == 1 and groups[0][0].get('role') == 'user':
                groups[0][0] = {**groups[0][0], 'content': str(groups[0][0].get('content', ''))[:2400]}
                break
            groups.pop(0)
        compacted = fixed + [m for g in groups for m in g]
        # Never shorten the user objective or harness policy. First shed derived evidence.
        budget = self.max_tokens - self.reserve_tokens - tool_tokens
        for prefix in ("Task reference material", "Project history"):
            excess = estimated_tokens(compacted) - budget
            if excess <= 0:
                break
            for i, item in enumerate(compacted):
                text = str(item.get("content", ""))
                if item.get("role") == "system" and text.startswith(prefix):
                    keep = max(180, len(text) - excess * 4 - 100)
                    if keep < len(text):
                        compacted[i] = {**item, "content": text[:keep] + "\n[Excerpt truncated. Check the original.]"}
        return compacted
