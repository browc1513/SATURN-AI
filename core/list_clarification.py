"""Short-lived, session-local clarification for incomplete list commands."""

import re
import threading
import time
from collections import OrderedDict

from assistant_tools.list_tool import (
    _normalize_reference, _split_items, _strip_command_wrappers,
    apply_list_operation, get_all_lists,
)


class ListClarifications:
    """Ask for the target list before changing anything; never infer or create it."""

    def __init__(self, ttl=30, clock=time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self._pending = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(session_id):
        return str(session_id or "default").strip() or "default"

    def clear(self, session_id):
        with self._lock:
            self._pending.pop(self.key(session_id), None)

    def _prompt(self, action, items, session_id):
        names = get_all_lists()["lists"]
        if not names:
            return {
                "success": False, "domain": "lists",
                "response": "You don't have any lists yet. Please create a list first.",
                "data": {"action": "clarification_unavailable"},
            }
        with self._lock:
            key = self.key(session_id)
            self._pending[key] = (self.clock() + self.ttl, action, items)
            self._pending.move_to_end(key)
            while len(self._pending) > 128:
                self._pending.popitem(last=False)
        options = ", ".join(entry["display_name"] for entry in names)
        return {
            "success": False, "domain": "lists",
            "response": f"Which list did you mean? Your lists are: {options}.",
            "data": {"action": "clarify_list", "follow_up_required": True},
        }

    def begin(self, text, session_id):
        command = _strip_command_wrappers(text)
        match = re.fullmatch(
            r"(add|put|append|include|remove|take)\s+(.+?)\s+"
            r"(?:to|on|in|from|off)\s+(?:(?:my|the|a)\s+)?list",
            command, re.I,
        )
        if match:
            action = "remove" if match[1].lower() in {"take", "remove"} else "add"
            # Refuse contradictory prepositions and unrelated command shapes.
            separator = re.search(r"\s+(to|on|in|from|off)\s+(?:(?:my|the|a)\s+)?list$", command, re.I)
            if not separator or (action == "remove") != (separator[1].lower() in {"from", "off"}):
                return None
            items = _split_items(match[2])
            if items:
                return self._prompt(action, items, session_id)
        if re.fullmatch(
            r"(?:show|read|view|open)(?:\s+me)?\s+(?:(?:my|the)\s+)?list|"
            r"what(?:['’]s| is)\s+(?:on|in)\s+(?:(?:my|the)\s+)?list",
            command, re.I,
        ):
            return self._prompt("show", [], session_id)
        return None

    def resolve(self, text, session_id):
        """Consume an exact existing list name once, or let a new query proceed."""
        with self._lock:
            pending = self._pending.pop(self.key(session_id), None)
        if pending is None or self.clock() >= pending[0]:
            return None
        name = _normalize_reference(_strip_command_wrappers(text))
        names = {entry["name"] for entry in get_all_lists()["lists"]}
        if name not in names:
            # Never interpret an unknown answer as a new list or a mutation.
            # A sufficiently clear new command can be processed normally.
            return None
        _, action, items = pending
        data = apply_list_operation(action, name, items)
        result = {
            "success": data["success"], "domain": "lists",
            "response": data["response"], "data": data,
        }
        if "speech_text" in data:
            result["speech_text"] = data["speech_text"]
        return result
