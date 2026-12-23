"""Prepare readable speech without changing SATURN's displayed answers."""

import html
import re

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF"
    "\uFE0F\u200D\U0001F3FB-\U0001F3FF]"
)

_MATH_COMMANDS = {
    "times": "times", "cdot": "times", "div": "divided by",
    "pm": "plus or minus", "mp": "minus or plus", "neq": "not equal to",
    "ne": "not equal to", "le": "less than or equal to",
    "leq": "less than or equal to", "ge": "greater than or equal to",
    "geq": "greater than or equal to", "approx": "approximately equal to",
    "infty": "infinity", "pi": "pi", "theta": "theta", "lambda": "lambda",
    "alpha": "alpha", "beta": "beta", "gamma": "gamma", "delta": "delta",
    "Delta": "delta", "mu": "mu", "sigma": "sigma", "omega": "omega",
    "rho": "rho", "epsilon": "epsilon", "phi": "phi", "partial": "partial",
    "nabla": "del", "sum": "sum", "int": "integral", "lim": "limit",
    "sin": "sine", "cos": "cosine", "tan": "tangent", "ln": "natural log",
    "log": "log", "exp": "exponential", "rightarrow": "approaches",
    "left": "", "right": "", "quad": " ", "qquad": " ", "displaystyle": "",
}


def _speak_math(text):
    """Speak common algebra/LaTeX, preserving the displayed expression."""
    # Replace innermost grouped expressions first; bounded to avoid
    # pathological input. Grouped fractions retain numerator/denominator.
    for _ in range(20):
        previous = text
        text = re.sub(
            r"\\(?:frac|dfrac|tfrac)\{([^{}]*)\}\{([^{}]*)\}",
            r"(fraction with numerator \1 and denominator \2)", text,
        )
        text = re.sub(r"\\sqrt\{([^{}]*)\}", r"(square root of \1)", text)
        text = re.sub(
            r"\\(?:mathrm|text|mathbf|mathit|operatorname)\{([^{}]*)\}", r"\1", text
        )
        text = re.sub(r"\^\{([^{}]*)\}", r" to the power of (\1)", text)
        text = re.sub(r"_\{([^{}]*)\}", r" subscript (\1)", text)
        if text == previous:
            break
    text = re.sub(
        r"\\([A-Za-z]+)",
        lambda match: f" {_MATH_COMMANDS.get(match[1], match[1])} ",
        text,
    )
    text = re.sub(r"\\[,;! ]", " ", text)
    text = re.sub(r"\^\s*([+-]?\d+|[A-Za-z])", r" to the power of \1", text)
    text = re.sub(r"_\s*([A-Za-z0-9]+)", r" subscript \1", text)
    for symbol, word in (
        ("≠", " not equal to "), ("≤", " less than or equal to "),
        ("≥", " greater than or equal to "), ("≈", " approximately equal to "),
        ("=", " equals "), ("<", " less than "), (">", " greater than "),
        ("+", " plus "), ("−", " minus "), ("-", " minus "),
        ("/", " divided by "), ("*", " times "),
    ):
        text = text.replace(symbol, word)
    return text.replace("{", " ").replace("}", " ")


def _remove_url(match):
    # Preserve sentence punctuation outside a bare link.
    trailing = re.search(r"[.,!?;:]+$", match[0])
    return trailing[0] if trailing else ""


def to_speech_text(value):
    """Convert common Markdown, emoji, links and math into natural speech."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = text.replace("S.A.T.U.R.N.", "Saturn").replace("\u00c2\u00b0", "\u00b0")

    # Preserve math through Markdown processing (underscores and stars can
    # mean very different things inside mathematical notation).
    math = []
    def protect(match):
        expression = next(group for group in match.groups() if group is not None)
        math.append(_speak_math(expression))
        return f"\x00MATH{len(math) - 1}\x00"

    text = re.sub(
        r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|"
        r"(?<!\$)\$([^$\n]+)\$(?!\$)",
        protect, text, flags=re.DOTALL,
    )

    text = re.sub(r"!?\[([^]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"<((?:https?://|www\.)[^>]+)>", r"\1", text, flags=re.I)
    text = re.sub(r"(?:https?://|www\.)[^\s<>\])]+", _remove_url, text, flags=re.I)
    text = re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", text)

    # Strip Markdown layout markers, keeping meaningful content.
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*(?:```|~~~)[^\n]*$", "", text)
    text = re.sub(r"(?m)^\s*(?:[-*_]\s*){3,}$", "", text)
    text = re.sub(r"(?m)^\s*\|?\s*[:|-]+(?:\s*\|\s*[:|-]+)+\s*\|?\s*$", "", text)
    text = re.sub(r"(?m)^\s{0,3}(?:[-*+]\s+|\d+[.)]\s+|>\s*)", "", text)
    text = re.sub(r"(?m)^\s*\[(?: |x|X)\]\s+", "", text)
    text = re.sub(r"(?<!\w)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\w)", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"\1", text)
    text = re.sub(r"(?<![\w_])_([^_\n]+)_(?![\w_])", r"\1", text)
    text = text.replace("`", "").replace("~~", "")
    text = re.sub(r"(?m)^\s*\|\s*|\s*\|\s*$", "", text)
    text = re.sub(r"\s+\|\s+", ", ", text)

    text = re.sub(r"(?<=\w)\s*\*\*\s*(?=\w)", " to the power of ", text)
    text = re.sub(r"(?<=\w)\s*\*\s*(?=\w)", " times ", text)
    text = re.sub(r"(?<=\w)\s*\^\s*(?=[\w+-])", " to the power of ", text)
    text = re.sub(
        r"(?<=[\w)])([⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)",
        lambda m: " to the power of " + m[1].translate(
            str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
        ),
        text,
    )
    for symbol, spoken in (
        ("×", " times "), ("÷", " divided by "), ("±", " plus or minus "),
        ("√", " square root of "), ("°F", " degrees Fahrenheit"),
        ("°C", " degrees Celsius"), ("≤", " less than or equal to "),
        ("≥", " greater than or equal to "), ("≠", " not equal to "),
    ):
        text = text.replace(symbol, spoken)
    text = re.sub(r"(?<=\d)\s*%", " percent", text)

    for index, expression in enumerate(math):
        text = text.replace(f"\x00MATH{index}\x00", expression)

    text = re.sub(r"[0-9#*]\uFE0F?\u20E3", "", text)  # Keycap emoji.
    text = _EMOJI.sub("", text)
    text = re.sub(r"(?<!\w):[A-Za-z][A-Za-z0-9_+-]*:(?!\w)", "", text)
    text = re.sub(r"[#*]+", "", text)
    text = re.sub(r"\s*\n+\s*", ". ", text)
    text = re.sub(r"\s+([.,;!?])", r"\1", text)
    text = re.sub(r"\.{2,}", ".", text)
    cleaned = " ".join(text.split())
    cleaned = re.sub(r"^\.\s+", "", cleaned)
    return "" if cleaned in {".", ",", ";"} else cleaned


def spoken_response(result):
    """Honor explicit spoken text, including an intentionally silent reply."""
    if not isinstance(result, dict):
        return ""
    return to_speech_text(result.get("speech_text", result.get("response", "")))
