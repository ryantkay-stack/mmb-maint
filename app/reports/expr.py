"""The report formula language.

A formula is parsed into a tree and evaluated by walking that tree. Nothing is passed to Python's
eval, and a formula cannot read records, call the database, touch files or reach the network. The
only things a formula can name are fields of the report's source, other formulas, and the functions
listed in FUNCTIONS.

Rules the user sees:
- Text is in double or single quotes. Numbers are plain. Dates are fields or results of date functions.
- Division by zero gives a blank result (use if(...) to choose another value).
- A blank (None) value makes arithmetic and comparisons blank. In and/or/if, blank counts as false.
- Text comparisons ignore upper and lower case.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

MAX_LENGTH = 500
MAX_DEPTH = 40

# name -> (smallest number of arguments, largest number of arguments or None for no limit)
FUNCTIONS = {
    "if": (2, 3), "and": (1, None), "or": (1, None), "coalesce": (1, None),
    "round": (1, 2), "min": (1, None), "max": (1, None), "abs": (1, 1),
    "days_between": (2, 2), "add_days": (2, 2), "year": (1, 1), "month": (1, 1),
    "text": (1, 1), "upper": (1, 1), "lower": (1, 1), "left": (2, 2), "right": (2, 2),
    "contains": (2, 2),
}
KEYWORDS = {"and", "or", "not", "true", "false", "null"}


class FormulaError(ValueError):
    """A plain-language problem with a formula. The message is shown to the person as it is."""

    def __init__(self, message: str, position: int | None = None):
        super().__init__(message)
        self.message = message
        self.position = position


# ---- Tokens -------------------------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPS = ("<>", "<=", ">=", "<", ">", "=", "+", "-", "*", "/", "(", ")", ",")


def _tokenize(text: str) -> list[tuple[str, object, int]]:
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "\"'":
            end = text.find(ch, i + 1)
            if end == -1:
                raise FormulaError(f"A text value is missing its closing quote. Add {ch} after the text.", i)
            tokens.append(("str", text[i + 1:end], i))
            i = end + 1
            continue
        m = _NUMBER.match(text, i)
        if m:
            raw = m.group(0)
            tokens.append(("num", float(raw) if "." in raw else int(raw), i))
            i = m.end()
            continue
        m = _NAME.match(text, i)
        if m:
            word = m.group(0)
            tokens.append(("kw" if word.lower() in KEYWORDS else "name", word.lower() if word.lower() in KEYWORDS else word, i))
            i = m.end()
            continue
        for op in _OPS:
            if text.startswith(op, i):
                tokens.append(("op", op, i))
                i += len(op)
                break
        else:
            raise FormulaError(f"The character '{ch}' is not allowed in a formula.", i)
    return tokens


# ---- Parser (recursive descent) -----------------------------------------------------------------
# Tree nodes are tuples:
#   ("num", value) ("str", value) ("lit", value) ("name", name, pos) ("call", name, args, pos)
#   ("bin", op, left, right) ("neg", operand) ("not", operand)

class _Parser:
    def __init__(self, tokens: list, text: str):
        self.tokens = tokens
        self.text = text
        self.i = 0
        self.depth = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None, len(self.text))

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def expect_op(self, op: str):
        kind, value, pos = self.peek()
        if kind == "op" and value == op:
            self.i += 1
            return
        if kind is None:
            raise FormulaError(f"The formula ends too soon. Add '{op}' to finish it.", pos)
        raise FormulaError(f"Expected '{op}' here.", pos)

    def enter(self, pos: int):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaError("This formula is nested too deeply. Simplify it by naming part of it as a formula.", pos)

    def leave(self):
        self.depth -= 1

    def parse(self):
        if not self.tokens:
            raise FormulaError("The formula is empty. Type an expression, for example: days_between(opened, completed)", 0)
        node = self.or_expr()
        kind, value, pos = self.peek()
        if kind is not None:
            if value == ")":
                raise FormulaError("There is a closing bracket with no opening bracket before it.", pos)
            raise FormulaError(f"Unexpected '{value}' here. Check for a missing operator or bracket.", pos)
        return node

    def or_expr(self):
        node = self.and_expr()
        while self.peek()[:2] == ("kw", "or"):
            self.take()
            node = ("bin", "or", node, self.and_expr())
        return node

    def and_expr(self):
        node = self.not_expr()
        while self.peek()[:2] == ("kw", "and"):
            self.take()
            node = ("bin", "and", node, self.not_expr())
        return node

    def not_expr(self):
        if self.peek()[:2] == ("kw", "not"):
            pos = self.take()[2]
            self.enter(pos)
            node = ("not", self.not_expr())
            self.leave()
            return node
        return self.comparison()

    def comparison(self):
        node = self.additive()
        kind, value, _ = self.peek()
        if kind == "op" and value in ("=", "<>", "<", "<=", ">", ">="):
            self.take()
            node = ("bin", value, node, self.additive())
        return node

    def additive(self):
        node = self.term()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            node = ("bin", op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.peek()[:2] == ("op", "-"):
            pos = self.take()[2]
            self.enter(pos)
            node = ("neg", self.unary())
            self.leave()
            return node
        return self.primary()

    def primary(self):
        kind, value, pos = self.peek()
        if kind is None:
            raise FormulaError("The formula ends too soon. Check that every bracket and quote is closed.", pos)
        if kind == "num":
            self.take()
            return ("num", value)
        if kind == "str":
            self.take()
            return ("str", value)
        if kind == "kw" and value in ("true", "false", "null"):
            self.take()
            return ("lit", {"true": True, "false": False, "null": None}[value])
        if kind == "name":
            self.take()
            if self.peek()[:2] == ("op", "("):
                self.take()
                args = []
                self.enter(pos)
                if self.peek()[:2] != ("op", ")"):
                    args.append(self.or_expr())
                    while self.peek()[:2] == ("op", ","):
                        self.take()
                        args.append(self.or_expr())
                self.expect_op(")")
                self.leave()
                return ("call", value, args, pos)
            return ("name", value, pos)
        if kind == "op" and value == "(":
            self.take()
            self.enter(pos)
            node = self.or_expr()
            self.expect_op(")")
            self.leave()
            return node
        if kind == "op" and value == ")":
            raise FormulaError("There is a closing bracket with no opening bracket before it.", pos)
        if kind == "kw":
            raise FormulaError(f"'{value}' is in the wrong place in this formula.", pos)
        raise FormulaError(f"Expected a field, a number, some text or a function here, not '{value}'.", pos)


def parse(text: str):
    """The formula as a tree. Raises FormulaError with a plain message."""
    if text is None:
        raise FormulaError("The formula is empty.")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"This formula is {len(text)} characters long. The limit is {MAX_LENGTH}.")
    tokens = _tokenize(text)
    return _Parser(tokens, text).parse()


def names_used(node, functions: set | None = None) -> tuple[set, set]:
    """(field or formula names used, function names used) in a tree."""
    names, calls = set(), set()

    def walk(n):
        kind = n[0]
        if kind == "name":
            names.add(n[1])
        elif kind == "call":
            calls.add(n[1])
            for arg in n[2]:
                walk(arg)
        elif kind == "bin":
            walk(n[2])
            walk(n[3])
        elif kind in ("neg", "not"):
            walk(n[1])
    walk(node)
    return names, calls


def check_syntax(node, known_names: set, hidden_names: set = frozenset(), other_formula_names: set = frozenset()) -> list[str]:
    """Problems that can be found without any data: unknown names, unknown functions, wrong number of arguments."""
    problems = []
    names, calls = _all_names(node)
    for name in sorted(names):
        if name in known_names or name in other_formula_names:
            continue
        if name in hidden_names:
            problems.append(f"'{name}' is not available to your account.")
            continue
        close = difflib.get_close_matches(name, sorted(known_names | set(other_formula_names)), n=1)
        hint = f" Did you mean '{close[0]}'?" if close else ""
        problems.append(f"'{name}' is not a field or formula in this report.{hint}")
    for fn in sorted(calls):
        if fn not in FUNCTIONS:
            close = difflib.get_close_matches(fn, list(FUNCTIONS), n=1)
            hint = f" Did you mean '{close[0]}'?" if close else f" The functions are: {', '.join(FUNCTIONS)}."
            problems.append(f"'{fn}' is not a known function.{hint}")
    for name, n_args, lo_hi in _call_arities(node):
        lo, hi = lo_hi
        if n_args < lo or (hi is not None and n_args > hi):
            need = f"{lo}" if lo == hi else (f"{lo} or more" if hi is None else f"{lo} to {hi}")
            problems.append(f"'{name}' needs {need} value(s) and was given {n_args}.")
    return problems


def _all_names(node):
    return names_used(node)


def _call_arities(node):
    out = []

    def walk(n):
        if n[0] == "call":
            out.append((n[1], len(n[2]), FUNCTIONS.get(n[1], (0, None))))
            for arg in n[2]:
                walk(arg)
        elif n[0] == "bin":
            walk(n[2])
            walk(n[3])
        elif n[0] in ("neg", "not"):
            walk(n[1])
    walk(node)
    return out


def formula_names(expression_by_name: dict[str, str]) -> dict[str, set]:
    """For each named formula, the other formula names it uses. Used to find circular references."""
    graph = {}
    for name, text in expression_by_name.items():
        try:
            names, _ = names_used(parse(text))
        except FormulaError:
            names = set()
        graph[name] = {n for n in names if n in expression_by_name}
    return graph


def find_cycle(graph: dict[str, set]) -> list[str] | None:
    """A list of names forming a loop, or None."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(name):
        state[name] = 1
        stack.append(name)
        for nxt in sorted(graph.get(name, ())):
            if state.get(nxt) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if state.get(nxt) is None:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[name] = 2
        return None

    for name in sorted(graph):
        if state.get(name) is None:
            found = visit(name)
            if found:
                return found
    return None


# ---- Evaluation ---------------------------------------------------------------------------------

def _as_date(value):
    if isinstance(value, dt.datetime):
        return value.date()
    return value


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _truthy(v) -> bool:
    return bool(v) if v is not None else False


def _text(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, (dt.date, dt.datetime)):
        return _as_date(v).isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _comparable(a, b):
    a, b = _as_date(a), _as_date(b)
    if isinstance(a, str) and isinstance(b, str):
        return a.lower(), b.lower()
    if _is_number(a) and _is_number(b):
        return a, b
    if isinstance(a, dt.date) and isinstance(b, dt.date):
        return a, b
    if isinstance(a, bool) and isinstance(b, bool):
        return a, b
    return None


class Evaluator:
    """Evaluates one formula tree against one row of values.

    values: the row's field values by name. formulas: named formula trees by name (library and
    report formulas together). A formula that refers back to itself is stopped with a plain message.
    """

    def __init__(self, values: dict, formulas: dict | None = None):
        self.values = values
        self.formulas = formulas or {}

    def run(self, node, stack: tuple = ()):
        kind = node[0]
        if kind in ("num", "str"):
            return node[1]
        if kind == "lit":
            return node[1]
        if kind == "name":
            name = node[1]
            if name in self.values:
                return self.values[name]
            if name in self.formulas:
                if name in stack:
                    raise FormulaError(f"'{name}' refers to itself. Remove the loop.")
                return self.run(self.formulas[name], stack + (name,))
            raise FormulaError(f"'{name}' is not a field or formula in this report.")
        if kind == "neg":
            v = self.run(node[1], stack)
            return None if v is None else -v
        if kind == "not":
            return not _truthy(self.run(node[1], stack))
        if kind == "bin":
            return self._binary(node, stack)
        if kind == "call":
            return self._call(node, stack)
        raise FormulaError("This formula could not be read.")

    def _binary(self, node, stack):
        op = node[1]
        if op == "and":
            return _truthy(self.run(node[2], stack)) and _truthy(self.run(node[3], stack))
        if op == "or":
            return _truthy(self.run(node[2], stack)) or _truthy(self.run(node[3], stack))
        a = self.run(node[2], stack)
        b = self.run(node[3], stack)
        if a is None or b is None:
            return None
        if op in ("=", "<>", "<", "<=", ">", ">="):
            pair = _comparable(a, b)
            if pair is None:
                return None if op not in ("<>",) else True
            x, y = pair
            return {"=": x == y, "<>": x != y, "<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]
        a, b = _as_date(a), _as_date(b)
        if op == "+":
            if isinstance(a, dt.date) and _is_number(b):
                return a + dt.timedelta(days=int(b))
            if _is_number(a) and _is_number(b):
                return a + b
            return None
        if op == "-":
            if isinstance(a, dt.date) and isinstance(b, dt.date):
                return (a - b).days
            if isinstance(a, dt.date) and _is_number(b):
                return a - dt.timedelta(days=int(b))
            if _is_number(a) and _is_number(b):
                return a - b
            return None
        if op == "*":
            return a * b if _is_number(a) and _is_number(b) else None
        if op == "/":
            if _is_number(a) and _is_number(b):
                return None if b == 0 else a / b
            return None
        raise FormulaError(f"'{op}' is not an operator in this formula language.")

    def _call(self, node, stack):
        name, args = node[1], node[2]
        if name == "if":
            cond = _truthy(self.run(args[0], stack))
            if cond:
                return self.run(args[1], stack)
            return self.run(args[2], stack) if len(args) == 3 else None
        if name == "and":
            return all(_truthy(self.run(a, stack)) for a in args)
        if name == "or":
            return any(_truthy(self.run(a, stack)) for a in args)
        if name == "coalesce":
            for a in args:
                v = self.run(a, stack)
                if v is not None:
                    return v
            return None
        vals = [self.run(a, stack) for a in args]
        if name in ("min", "max"):
            present = [v for v in vals if v is not None]
            if not present:
                return None
            return min(present) if name == "min" else max(present)
        if any(v is None for v in vals):
            return None
        if name == "round":
            digits = int(vals[1]) if len(vals) == 2 else 0
            return round(vals[0], digits) if _is_number(vals[0]) else None
        if name == "abs":
            return abs(vals[0]) if _is_number(vals[0]) else None
        if name == "days_between":
            a, b = _as_date(vals[0]), _as_date(vals[1])
            return (b - a).days if isinstance(a, dt.date) and isinstance(b, dt.date) else None
        if name == "add_days":
            d = _as_date(vals[0])
            return d + dt.timedelta(days=int(vals[1])) if isinstance(d, dt.date) and _is_number(vals[1]) else None
        if name in ("year", "month"):
            d = _as_date(vals[0])
            if not isinstance(d, dt.date):
                return None
            return d.year if name == "year" else d.month
        if name == "text":
            return _text(vals[0])
        if name == "upper":
            return _text(vals[0]).upper()
        if name == "lower":
            return _text(vals[0]).lower()
        if name in ("left", "right"):
            s, n = _text(vals[0]), int(vals[1])
            if n < 0:
                return None
            return s[:n] if name == "left" else (s[len(s) - n:] if n else "")
        if name == "contains":
            return _text(vals[1]).lower() in _text(vals[0]).lower()
        raise FormulaError(f"'{name}' is not a known function.")


def evaluate(node, values: dict, formulas: dict | None = None):
    """The value of a formula tree for one row. Raises FormulaError if the formula cannot run."""
    return Evaluator(values, formulas).run(node)
