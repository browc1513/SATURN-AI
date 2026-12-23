"""
S.A.T.U.R.N. List Tool

Persistent local list management stored in:
    data/saturn_lists.json

Supported actions:
    create
    show
    add
    remove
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
    except (json.JSONDecodeError, OSError):
        data = {}

    if not isinstance(data, dict):
        data = {}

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


def _split_items(text):
    """
    Split common natural-language item lists.

    Examples:
        "milk"
        "milk and eggs"
        "milk, eggs, and bread"
    """

    text = str(text).strip()

    text = re.sub(
        r"\s*,\s*and\s+",
        ", ",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(
        r"\s+and\s+",
        ", ",
        text,
        flags=re.IGNORECASE,
    )

    parts = [
        item.strip(" ,.!?")
        for item in text.split(",")
    ]

    return [
        item
        for item in parts
        if item
    ]


def parse_list_command(text):
    """Parse a complete list command once, with no side effects.

    Command verbs are recognized only at the start of the request.
    Never infer a list name from unmatched text or invent a default.
    """
    command = str(text).strip().rstrip(".!?").strip()
    command = re.sub(
        r"^(?:(?:please|can you|could you|would you)\s+)+",
        "",
        command,
        flags=re.IGNORECASE,
    )
    command = re.sub(r"[,]?\s+please$", "", command, flags=re.IGNORECASE)

    if re.fullmatch(
        r"(?:what\s+lists\s+do\s+i\s+have|"
        r"(?:show|list|tell)\s+(?:me\s+)?(?:all\s+)?"
        r"(?:my\s+|the\s+)?lists|"
        r"what\s+are\s+(?:all\s+)?(?:my\s+|the\s+)?lists)",
        command,
        flags=re.IGNORECASE,
    ):
        return "show_all", None, []

    # Prefer the explicit "to/from my/the/a ..." delimiter so phrases
    # like "call to action" and list names like "places to visit" work.
    item_match = re.fullmatch(
        r"(?P<verb>add|remove|delete)\s+(?P<body>.+)",
        command,
        flags=re.IGNORECASE,
    )
    if item_match:
        verb = item_match["verb"].lower()
        action = "add" if verb == "add" else "remove"
        separator = "to" if action == "add" else "from"
        body = item_match["body"]
        target_patterns = [
            rf"(?P<items>.+)\s+{separator}\s+(?P<name>(?:my|the|a|an)\s+.*?)\s+list",
            rf"(?P<items>.+)\s+{separator}\s+(?P<name>.+?)\s+list",
        ]
        if action == "add" or verb == "remove" or re.search(
            rf"\b{separator}\b", body, flags=re.IGNORECASE
        ):
            for pattern in target_patterns:
                match = re.fullmatch(pattern, body, flags=re.IGNORECASE)
                if match:
                    name = _normalize_list_name(match["name"])
                    items = _split_items(match["items"])
                    if name and items:
                        return action, name, items
                    return None
            return None

    patterns = [
        (
            "create",
            r"(?:create|make)(?:\s+me)?\s+"
            r"(?:(?:a|an|my|the)\s+)?(?:new\s+)?"
            r"list\s+(?:called|named)\s+(?P<name>.+)",
        ),
        (
            "create",
            r"(?:create|make)(?:\s+me)?\s+"
            r"(?P<name>.+?)\s+list",
        ),
        (
            "show",
            r"(?:show|view|open|read)(?:\s+me)?\s+"
            r"(?P<name>.+?)\s+list",
        ),
        ("show", r"what(?:['’]s| is)\s+on\s+(?P<name>.+?)\s+list"),
        ("clear", r"clear\s+(?P<name>.+?)\s+list"),
        ("delete", r"delete\s+(?P<name>.+?)\s+list"),
    ]
    for action, pattern in patterns:
        match = re.fullmatch(pattern, command, flags=re.IGNORECASE)
        if match:
            name = _normalize_list_name(match["name"])
            # "make a list of ..." is a request for generated content,
            # not a request to create a persistent list.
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
                "Please specify the action and list name."
            ),
            "error": "List command not detected.",
        }
    return apply_list_operation(*parsed)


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

    items = [str(item).strip() for item in items if str(item).strip()]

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

        existing_lower = {
            str(item).lower()
            for item in lists[list_name]
        }

        for item in items:
            if item.lower() not in existing_lower:
                lists[list_name].append(
                    item
                )
                existing_lower.add(
                    item.lower()
                )
                added.append(
                    item
                )

        _save_lists(
            lists
        )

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

        return {
            "success": True,
            "action": action,
            "list_name": list_name,
            "items": lists[list_name],
            "added": added,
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

        for requested_item in items:

            for existing_item in list(
                lists[list_name]
            ):

                if (
                    str(existing_item).lower()
                    == requested_item.lower()
                ):
                    lists[list_name].remove(
                        existing_item
                    )
                    removed.append(
                        existing_item
                    )
                    break

        _save_lists(
            lists
        )

        if removed:
            response = (
                f"I removed {_format_enumeration(removed)} from your "
                f"{display_name} list."
            )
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
