"""
S.A.T.U.R.N. List Tool

Persistent local list management stored in:
    data/saturn_lists.json

Supported actions:
    create
    show
    add
    remove
    update
    clear
    delete
"""

import json
import os
import re

from functools import wraps
from assistant_tools.storage_tool import atomic_save_json, storage_transaction


PROJECT_ROOT = os.path.dirname(
    os.path.dirname(
        os.path.abspath(__file__)
    )
)

DATA_DIR = os.path.join(
    PROJECT_ROOT,
    "data",
)

LISTS_FILE = os.path.join(
    DATA_DIR,
    "saturn_lists.json",
)


def _ensure_storage():
    os.makedirs(DATA_DIR, exist_ok=True)

    if not os.path.exists(LISTS_FILE):
        atomic_save_json(LISTS_FILE, {})


def _load_lists():
    _ensure_storage()

    try:
        with open(LISTS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError) as error:
        raise ValueError("SATURN list storage could not be read.") from error

    if not isinstance(data, dict) or any(
        not isinstance(items, list) or any(not isinstance(item, str) for item in items)
        for items in data.values()
    ):
        raise ValueError("SATURN list storage has an invalid format.")

    return data


def _save_lists(data):
    atomic_save_json(LISTS_FILE, data)


def _normalize_list_name(name):
    name = str(name).strip().lower()

    name = re.sub(
        r"\b(?:my|the|a|an)\b",
        " ",
        name,
        flags=re.IGNORECASE,
    )

    name = re.sub(
        r"\blist\b",
        " ",
        name,
        flags=re.IGNORECASE,
    )

    name = re.sub(
        r"\s+",
        " ",
        name,
    ).strip()

    return name if any(character.isalnum() for character in name) else ""


def _display_name(name):
    return " ".join(
        word.capitalize()
        for word in str(name).split()
    )


def _format_enumeration(values):
    """Join list names or items into natural English."""
    values = [str(value) for value in values]
    if len(values) < 2:
        return "".join(values)
    if len(values) == 2:
        return " and ".join(values)
    return ", ".join(values[:-1]) + ", and " + values[-1]


_QUOTED_TEXT = re.compile(r'"(?:\\.|[^"\\])*"|“[^”]*”')


def _mask_quotes(text):
    """Keep character offsets while hiding delimiters inside double quotes."""
    masked = _QUOTED_TEXT.sub(
        lambda match: "\x00" * len(match.group()), text
    )
    if any(quote in masked for quote in '"“”'):
        return None
    return masked


def _literal_item(text):
    text = text.strip()
    if _QUOTED_TEXT.fullmatch(text):
        return re.sub(r'\\(["\\])', r'\1', text[1:-1]).strip()
    return text


def _split_items(text):
    """Split on unquoted commas, semicolons, newlines, or 'and'."""
    masked = _mask_quotes(text)
    if masked is None:
        return None
    # Treat an Oxford comma followed by "and" as a single separator.
    separator = r"\s*[,;\n]\s*(?:and\s+)?|\s+and\s+"
    items = []
    start = 0
    for match in re.finditer(separator, masked, flags=re.IGNORECASE):
        items.append(_literal_item(text[start:match.start()]))
        start = match.end()
    items.append(_literal_item(text[start:]))
    if not all(items) or not all(any(c.isalnum() for c in item) for item in items):
        return None
    return items


def _strip_command_wrappers(text):
    command = str(text).strip().rstrip(".!?").strip()
    command = re.sub(
        r"^(?:(?:please|can you|could you|would you)\s+)+",
        "",
        command,
        flags=re.IGNORECASE,
    )
    return re.sub(r"[,]?\s+please$", "", command, flags=re.IGNORECASE)


def _normalize_reference(text):
    # A quoted name may follow a conversational article ("my ...").
    text = re.sub(r"^(?:my|the|a|an)\s+", "", text.strip(), flags=re.I)
    return _normalize_list_name(_literal_item(text))


def _match_target(text):
    """Parse a named list reference without guessing a missing name."""
    masked = _mask_quotes(text)
    if masked is None:
        return None
    named = re.fullmatch(
        r"(?:(?:my|the|a|an)\s+)?list\s+(?:called|named)\s+(?P<name>.+)",
        masked,
        flags=re.IGNORECASE,
    )
    ordinary = re.fullmatch(r"(?P<name>.+?)\s+list", masked, flags=re.IGNORECASE)
    match = named or ordinary
    if not match:
        return None
    name_value = text[match.start("name"):match.end("name")]
    name = _normalize_reference(name_value)
    if not name:
        return None
    # Prefer a possessive or explicit named target over ambiguous bare
    # prepositions in an item or a list name.
    score = (
        3 if re.match(r"my\s+", masked, re.I)
        else 2 if named or re.match(r"(?:the|a|an)\s+", masked, re.I)
        else 1
    )
    return name, score


def _split_target(body, prepositions):
    """Separate item text from a named list, rejecting tied interpretations."""
    masked = _mask_quotes(body)
    if masked is None:
        return None
    candidates = []
    for separator in re.finditer(
        rf"\s+(?:{prepositions})\s+", masked, flags=re.IGNORECASE
    ):
        target = _match_target(body[separator.end():])
        if target:
            name, score = target
            payload = body[:separator.start()].strip()
            if payload:
                candidates.append((score, payload, name))
    if not candidates:
        return None
    best_score = max(candidate[0] for candidate in candidates)
    best = [candidate for candidate in candidates if candidate[0] == best_score]
    if len(best) != 1:
        # Ask the user to quote the item or say "my [name] list".
        return None
    return best[0][1:]


def _parse_edit_payload(payload, separator):
    masked = _mask_quotes(payload)
    if masked is None:
        return None
    matches = list(re.finditer(
        rf"\s+{separator}\s+", masked, flags=re.IGNORECASE
    ))
    if len(matches) != 1:
        return None
    match = matches[0]
    old = _literal_item(payload[:match.start()])
    new = _literal_item(payload[match.end():])
    if not old or not new:
        return None
    return [old, new]


def parse_list_command(text):
    """Parse complete, explicitly named list operations without side effects."""
    command = _strip_command_wrappers(text)
    masked = _mask_quotes(command)
    if not masked:
        return None

    # Process only one named-list operation at a time; never interpret
    # a second command as a list name or as another item.
    if re.search(
        r"\blist\s*(?:[,;.]\s*|\s+and\s+|\s+then\s+)"
        r"(?:then\s+)?(?:add|put|append|create|make|remove|delete|"
        r"change|replace|edit|update|clear|empty)\b",
        masked,
        flags=re.IGNORECASE,
    ):
        return None

    if re.fullmatch(
        r"(?:what\s+lists\s+do\s+i\s+have|"
        r"(?:show|list|tell|read)\s+(?:me\s+)?(?:all\s+)?"
        r"(?:my\s+|the\s+)?lists|"
        r"what\s+are\s+(?:all\s+)?(?:my\s+|the\s+)?lists)",
        masked,
        flags=re.IGNORECASE,
    ):
        return "show_all", None, []

    item_verbs = {
        "add": ("add", "to|on"),
        "put": ("add", "on|in|to"),
        "append": ("add", "to"),
        "include": ("add", "in|on"),
        "remove": ("remove", "from"),
        "delete": ("remove", "from"),
        "take": ("remove", "off|from"),
        "change": ("update", "on|in"),
        "edit": ("update", "on|in"),
        "update": ("update", "on|in"),
        "replace": ("update", "on|in"),
    }
    item_match = re.fullmatch(
        r"(?P<verb>" + "|".join(item_verbs) + r")\s+(?P<body>.+)",
        masked, flags=re.IGNORECASE | re.DOTALL,
    )
    if item_match:
        verb = item_match["verb"].lower()
        action, prepositions = item_verbs[verb]
        body = command[item_match.start("body"):item_match.end("body")]
        target = _split_target(body, prepositions)
        if target:
            payload, name = target
            items = (
                _parse_edit_payload(payload, "with" if verb == "replace" else "to")
                if action == "update" else _split_items(payload)
            )
            if items:
                return action, name, items
            return None
        # "delete my grocery list" may still be a whole-list deletion.
        # If the request looks like item removal, do not fall through.
        if verb != "delete" or re.search(r"\bfrom\b", masked, re.I):
            return None

    direct_target = re.fullmatch(
        r"(?P<verb>show|view|open|read|clear|empty|delete)\s+"
        r"(?P<target>(?:(?:my|the|a|an)\s+)?list\s+(?:called|named)\s+.+)",
        masked,
        flags=re.IGNORECASE,
    )
    if direct_target:
        verb = direct_target["verb"].lower()
        target = _match_target(command[direct_target.start("target"):])
        if target:
            action = "clear" if verb in {"clear", "empty"} else (
                "delete" if verb == "delete" else "show"
            )
            return action, target[0], []

    patterns = [
        (
            "create",
            r"(?:create|make)(?:\s+me)?\s+"
            r"(?:(?:a|an|my|the)\s+)?(?:new\s+)?"
            r"list\s+(?:called|named)\s+(?P<name>.+)",
        ),
        (
            "create",
            r"(?:create|make)(?:\s+me)?\s+(?P<name>.+?)\s+list",
        ),
        (
            "show",
            r"(?:show|read|tell)\s+(?:me\s+)?(?:the\s+)?"
            r"(?:contents|items)\s+(?:of|on|in)\s+(?P<name>.+?)\s+list",
        ),
        (
            "show",
            r"(?:show|view|open|list|read(?:\s+out)?)(?:\s+me)?\s+"
            r"(?P<name>.+?)\s+list",
        ),
        (
            "show",
            r"(?:tell\s+me\s+)?what(?:['’]s| is)\s+(?:on|in)\s+"
            r"(?P<name>.+?)\s+list",
        ),
        ("clear", r"(?:clear|empty)\s+(?:all\s+items\s+from\s+)?(?P<name>.+?)\s+list"),
        ("delete", r"delete\s+(?P<name>.+?)\s+list"),
    ]
    for action, pattern in patterns:
        match = re.fullmatch(pattern, masked, flags=re.IGNORECASE)
        if match:
            raw_name = command[match.start("name"):match.end("name")]
            name = _normalize_reference(raw_name)
            if action == "create" and (
                name == "new"
                or re.match(r"of\s+", name)
                or re.search(r"\blist\s*(?:,|and\b|then\b)", match["name"], re.I)
            ):
                return None
            if name:
                return action, name, []
            return None
    return None


def is_list_command_attempt(text):
    """Recognize incomplete list-management requests, not general list questions."""
    command = _strip_command_wrappers(text)
    if re.match(
        r"(?:make|create|show|give|read|tell)\s+(?:me\s+)?"
        r"(?:(?:a|the)\s+)?list\s+of\b",
        command, re.I,
    ) or re.match(r"(?:tell|show)\s+me\s+about\b", command, re.I):
        return False
    if not re.search(r"\blists?\b", command, re.I):
        return False
    return bool(re.match(
        r"(?:add|put|append|include|remove|delete|take|change|edit|update|replace|"
        r"create|make|clear|empty|show|view|open|read|tell)\b",
        command, re.I,
    ) or re.search(r"\bmy\b.+\blists?\b", command, re.I))


def _locked_list_operation(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        with storage_transaction(LISTS_FILE):
            return function(*args, **kwargs)

    return wrapper


@_locked_list_operation
def get_all_lists():
    """
    Return all persistent SATURN lists as structured data.

    This is the public programmatic interface for consumers
    such as the local API and PWA.
    """

    lists = _load_lists()

    return {
        "success": True,
        "lists": [
            {
                "name": name,
                "display_name": _display_name(name),
                "items": list(items),
            }
            for name, items in sorted(lists.items())
        ],
        "error": None,
    }

@_locked_list_operation
def update_list_item(list_name, old_item, new_item):
    """Replace one existing item without parsing its text as a command."""

    name = _normalize_list_name(list_name)
    old = str(old_item).strip()
    new = str(new_item).strip()
    lists = _load_lists()

    if not old or not new:
        return {
            "success": False,
            "action": "update",
            "list_name": name,
            "response": "List items cannot be empty.",
            "error": "Empty item.",
        }

    if name not in lists:
        return {
            "success": False,
            "action": "update",
            "list_name": name,
            "response": "That list does not exist.",
            "error": "List does not exist.",
        }

    index = next(
        (
            position
            for position, item in enumerate(lists[name])
            if str(item).casefold() == old.casefold()
        ),
        None,
    )
    if index is None:
        return {
            "success": False,
            "action": "update",
            "list_name": name,
            "response": "That item is no longer on the list.",
            "error": "Item does not exist.",
        }

    if any(
        position != index and str(item).casefold() == new.casefold()
        for position, item in enumerate(lists[name])
    ):
        return {
            "success": False,
            "action": "update",
            "list_name": name,
            "response": "That item is already on the list.",
            "error": "Duplicate item.",
        }

    lists[name][index] = new
    _save_lists(lists)
    return {
        "success": True,
        "action": "update",
        "list_name": name,
        "items": list(lists[name]),
        "old_item": old,
        "new_item": new,
        "response": (
            f"I changed {old} to {new} on your "
            f"{_display_name(name)} list."
        ),
        "error": None,
    }


def handle_list_query(text):
    """Handle a natural-language request only after a complete parse."""
    parsed = parse_list_command(text)
    if parsed is None:
        return {
            "success": False,
            "action": None,
            "response": (
                "I couldn't determine the list command. "
                "Please specify the action and list name, and use "
                "double quotes around items containing separators."
            ),
            "error": "List command not detected.",
        }
    action, name, items = parsed
    if action == "update":
        return update_list_item(name, *items)
    return apply_list_operation(action, name, items)


@_locked_list_operation
def apply_list_operation(action, list_name=None, items=()):
    """Apply an explicit operation to literal names and item values.

    Both natural-language and structured API requests share this
    storage path; only the former passes through the command parser.
    """
    if action == "show_all":
        lists = _load_lists()
        names = sorted(lists)
        if len(names) == 1:
            response = f"Your only list is {_display_name(names[0])}."
        elif names:
            response = "Your lists are: " + _format_enumeration(
                _display_name(name) for name in names
            ) + "."
        else:
            response = "You don't have any lists yet."

        return {
            "success": True,
            "action": "show_all",
            "lists": [
                {
                    "name": name,
                    "display_name": _display_name(name),
                    "items": list(lists[name]),
                }
                for name in names
            ],
            "response": response,
            "error": None,
        }

    list_name = _normalize_list_name(list_name) if list_name is not None else ""

    if action not in {"create", "show", "add", "remove", "clear", "delete"}:
        return {
            "success": False,
            "action": action,
            "response": "I couldn't determine the list action.",
            "error": "Invalid list action.",
        }

    if not list_name:
        return {
            "success": False,
            "action": action,
            "response": "Please specify a list name.",
            "error": "List name not detected.",
        }

    items = [str(item).strip() for item in items]
    if any(not item for item in items):
        return {
            "success": False,
            "action": action,
            "list_name": list_name,
            "response": "List items cannot be empty.",
            "error": "Empty item.",
        }

    lists = _load_lists()

    display_name = _display_name(
        list_name
    )

    # --------------------------------------------------------
    # CREATE
    # --------------------------------------------------------

    if action == "create":

        if list_name in lists:
            return {
                "success": True,
                "action": action,
                "list_name": list_name,
                "items": lists[list_name],
                "response": (
                    f"Your {display_name} list already exists."
                ),
                "error": None,
            }

        lists[list_name] = []
        _save_lists(
            lists
        )

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "items": [],
            "response": (
                f"I created your {display_name} list."
            ),
            "error": None,
        }

    # --------------------------------------------------------
    # ADD
    # --------------------------------------------------------

    if action == "add":

        if not items:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    "I couldn't determine what you wanted to add."
                ),
                "error": "No list items detected.",
            }

        if list_name not in lists:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    f"I couldn't find your {display_name} list. "
                    f"Please create it first."
                ),
                "error": "List does not exist.",
            }

        added = []
        skipped = []

        existing_lower = {
            str(item).casefold()
            for item in lists[list_name]
        }

        for item in items:
            if item.casefold() not in existing_lower:
                lists[list_name].append(
                    item
                )
                existing_lower.add(
                    item.casefold()
                )
                added.append(item)
            else:
                skipped.append(item)

        if added:
            _save_lists(lists)

        if not added:
            response = (
                f"Those items are already on your "
                f"{display_name} list."
            )
        else:
            response = (
                f"I added {_format_enumeration(added)} to your "
                f"{display_name} list."
            )
            if skipped:
                response += f" Already on the list: {_format_enumeration(skipped)}."

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "items": lists[list_name],
            "added": added,
            "skipped": skipped,
            "response": response,
            "error": None,
        }

    # --------------------------------------------------------
    # REMOVE ITEM(S)
    # --------------------------------------------------------

    if action == "remove":

        if list_name not in lists:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    f"I couldn't find a {display_name} list."
                ),
                "error": "List does not exist.",
            }

        if not items:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    "I couldn't determine what you wanted to remove."
                ),
                "error": "No list items detected.",
            }

        removed = []
        missing = []

        for requested_item in items:

            for existing_item in list(
                lists[list_name]
            ):

                if (
                    str(existing_item).casefold()
                    == requested_item.casefold()
                ):
                    lists[list_name].remove(
                        existing_item
                    )
                    removed.append(
                        existing_item
                    )
                    break
            else:
                missing.append(requested_item)

        if removed:
            _save_lists(lists)

        if removed:
            response = (
                f"I removed {_format_enumeration(removed)} from your "
                f"{display_name} list."
            )
            if missing:
                response += f" Not found: {_format_enumeration(missing)}."
        else:
            response = (
                f"I couldn't find those items on your "
                f"{display_name} list."
            )

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "items": lists[list_name],
            "removed": removed,
            "missing": missing,
            "response": response,
            "error": None,
        }

    # --------------------------------------------------------
    # CLEAR ITEMS
    # --------------------------------------------------------

    if action == "clear":

        if list_name not in lists:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    f"I couldn't find a {display_name} list."
                ),
                "error": "List does not exist.",
            }

        lists[list_name] = []
        _save_lists(
            lists
        )

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "items": [],
            "response": (
                f"I cleared your {display_name} list."
            ),
            "error": None,
        }

    # --------------------------------------------------------
    # DELETE LIST
    # --------------------------------------------------------

    if action == "delete":

        if list_name not in lists:
            return {
                "success": False,
                "action": action,
                "list_name": list_name,
                "response": (
                    f"I couldn't find a {display_name} list."
                ),
                "error": "List does not exist.",
            }

        del lists[list_name]

        _save_lists(
            lists
        )

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "response": (
                f"I deleted your {display_name} list."
            ),
            "error": None,
        }

    # --------------------------------------------------------
    # SHOW
    # --------------------------------------------------------

    if list_name not in lists:
        return {
            "success": False,
            "action": "show",
            "list_name": list_name,
            "response": (
                f"I couldn't find a {display_name} list."
            ),
            "error": "List does not exist.",
        }

    items = lists[list_name]

    if not items:
        response = (
            f"Your {display_name} list is empty."
        )

    else:
        lines = [
            f"{display_name} list:"
        ]

        for index, item in enumerate(
            items,
            start=1,
        ):
            lines.append(
                f"{index}. {item}"
            )

        response = "\n".join(
            lines
        )

    speech_text = (
        f"Your {display_name} list contains {_format_enumeration(items)}."
        if items
        else response
    )

    return {
        "success": True,
        "action": "show",
        "list_name": list_name,
        "items": items,
        "response": response,
        "speech_text": speech_text,
        "error": None,
    }
