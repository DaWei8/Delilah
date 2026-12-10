"""Instant local calculator for spoken math, roots, percentages, and date/time queries."""
import ast
import datetime as dt
import math
import operator
import re

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

FUNCS = {
    "sqrt": math.sqrt,
    "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x),
    "abs": abs,
    "round": round,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log10,
    "ln": math.log,
}

CONSTS = {"pi": math.pi, "e": math.e}

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}

HOLIDAYS = {
    "christmas": (12, 25),
    "new year": (1, 1),
    "new years": (1, 1),
    "valentine": (2, 14),
    "halloween": (10, 31),
}


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in CONSTS:
        return CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_safe_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        left, right = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS:
        args = [_safe_eval(a) for a in node.args]
        return FUNCS[node.func.id](*args)
    raise ValueError("unsupported expression")


def _fmt_num(val: float) -> str:
    if math.isnan(val) or math.isinf(val):
        raise ValueError("not finite")
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}"
    return f"{round(val, 4):,.4f}".rstrip("0").rstrip(".")


def _try_date_time(t: str):
    now = dt.datetime.now()
    today = now.date()

    # "what time is it" (plus short Whisper mishearings like "good time" / "the time")
    if re.search(r"\b(?:what(?:'s| is)?(?: the)? time|current time|tell me(?: the)? time|do you have(?: the)? time)\b", t) \
            or re.fullmatch(r"(?:please\s+)?(?:good|the|what)?\s*time(?:\s+(?:is it|now))?[?.!]*", t):
        from when import clock
        return f"It's {clock(now)}."

    # "what day is it" / "today's date"
    if re.search(r"\b(?:what(?:'s| is)?(?: the)? date|today'?s date|what day is (?:it|today))\b", t):
        return f"Today is {now.strftime('%A, %B')} {now.day}, {now.year}."

    # "how many days (are )?left in (this|the) year"
    if re.search(r"\b(?:how many )?days? (?:are )?left in (?:this |the )?year\b", t):
        end = dt.date(today.year, 12, 31)
        left = (end - today).days
        return f"There are {left} days left in {today.year}."

    # "how many days until <holiday or Month Day>"
    m = re.search(r"\b(?:how many )?days? (?:until|till|to|before) ([a-z]+(?: \d{1,2})?)\b", t)
    if m:
        target_str = m.group(1).strip()
        target_date = None
        for h, (mo, da) in HOLIDAYS.items():
            if h in target_str:
                target_date = dt.date(today.year, mo, da)
                if target_date < today:
                    target_date = dt.date(today.year + 1, mo, da)
                break
        if target_date is None:
            m2 = re.match(r"([a-z]+)\s+(\d{1,2})", target_str)
            if m2 and m2.group(1) in MONTHS:
                mo, da = MONTHS[m2.group(1)], int(m2.group(2))
                try:
                    target_date = dt.date(today.year, mo, da)
                    if target_date < today:
                        target_date = dt.date(today.year + 1, mo, da)
                except ValueError:
                    pass
        if target_date is not None:
            days = (target_date - today).days
            return f"{days} days until {target_date.strftime('%B')} {target_date.day}, {target_date.year}."

    return None


def _normalize_math(text: str) -> str:
    s = text.lower().strip()
    s = re.sub(r"^(?:hey |please |can you |could you )*", "", s)
    s = re.sub(r"^(?:what(?:'s| is)|calculate|compute|evaluate|solve|tell me)\s+(?:the\s+)?", "", s)
    s = s.rstrip("?.! ").replace(",", "")

    # Spoken functions & patterns
    s = re.sub(r"\bsquare root of\s+([0-9.]+|\([^)]+\))", r"sqrt(\1)", s)
    s = re.sub(r"\bcube root of\s+([0-9.]+|\([^)]+\))", r"cbrt(\1)", s)
    s = re.sub(r"([0-9.]+)\s*%\s*of\s+([0-9.]+)", r"((\1/100)*\2)", s)
    s = re.sub(r"([0-9.]+)\s+percent of\s+([0-9.]+)", r"((\1/100)*\2)", s)
    s = re.sub(r"([0-9.]+)\s+squared\b", r"(\1**2)", s)
    s = re.sub(r"([0-9.]+)\s+cubed\b", r"(\1**3)", s)

    # Spoken operators
    replacements = [
        (r"\bto the power of\b", "**"),
        (r"\braised to(?: the)?\b", "**"),
        (r"\bmultiplied by\b", "*"),
        (r"\bdivided by\b", "/"),
        (r"\btimes\b", "*"),
        (r"\bx\b", "*"),
        (r"\binto\b", "*"),
        (r"\bover\b", "/"),
        (r"\bplus\b", "+"),
        (r"\bminus\b", "-"),
        (r"\bmodulo\b|\bmod\b", "%"),
        (r"×", "*"),
        (r"÷", "/"),
        (r"\^", "**"),
    ]
    for pat, rep in replacements:
        s = re.sub(pat, f" {rep} ", s)
    return s.strip()


def try_calculate(text: str):
    """Return a clean spoken answer string if text is math or date/time, else None."""
    t = text.strip().lower()
    if not t:
        return None

    dt_ans = _try_date_time(t)
    if dt_ans:
        return dt_ans

    expr = _normalize_math(text)
    # Must contain at least one digit and one operator or function
    if not re.search(r"\d", expr):
        return None
    if not re.search(r"[+\-*/%]|sqrt|cbrt|sin|cos|tan|log|ln", expr):
        return None
    # Reject leftover non-math words so normal sentences aren't parsed as math
    stripped = re.sub(r"\b(?:sqrt|cbrt|abs|round|sin|cos|tan|log|ln|pi|e)\b", "", expr)
    if re.search(r"[a-z]", stripped):
        return None

    try:
        tree = ast.parse(expr, mode="eval")
        val = _safe_eval(tree)
        ans = _fmt_num(val)
        return f"The answer is {ans}."
    except Exception:
        return None


if __name__ == "__main__":
    tests = [
        "What is 45 times 378?",
        "what is the square root of 45.7?",
        "How many days are left in this year?",
        "what is 25 percent of 400",
        "12 squared plus 8",
        "how many days until Christmas",
        "what time is it",
        "open firefox",
    ]
    for q in tests:
        print(f"{q!r:44} -> {try_calculate(q)}")
