"""Deterministic computation for model-written programs (spec §4.1: an operation may use deterministic code; §14.3).

A program is accepted only when its syntax tree uses arithmetic, comparisons, names, simple loops and comprehensions,
calls to a short list of pure built-ins and to the math module. No imports, no attribute access except math.<name>,
no names starting with an underscore, no function or class definitions, no strings longer than 200 characters.
It then runs in a separate isolated interpreter (python -I) with CPU, memory and wall-clock limits, and must leave a
finite number in a variable named `result`.
"""
import ast
import json
import math
import subprocess
import sys

VERSION = "sandbox-v1"
MAX_PROGRAM = 4000
WALL_SECONDS = 5
SAFE_CALLS = frozenset({"abs", "round", "min", "max", "sum", "range", "len", "float", "int", "pow", "enumerate", "zip",
                        "list", "tuple", "sorted", "reversed", "any", "all", "print"})
ALLOWED = (ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.Name, ast.Load, ast.Store, ast.Constant, ast.BinOp,
           ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Attribute, ast.Tuple, ast.List, ast.Subscript,
           ast.Slice, ast.For, ast.If, ast.comprehension, ast.GeneratorExp, ast.ListComp, ast.keyword, ast.Pass,
           ast.operator, ast.unaryop, ast.cmpop, ast.boolop, ast.expr_context)

RUNNER = r"""
import json, math, resource, sys
for limit, value in ((resource.RLIMIT_CPU, 2), (resource.RLIMIT_DATA, 512 * 2**20)):
    try:
        resource.setrlimit(limit, (value, value))
    except (ValueError, OSError):
        pass
SAFE = {name: getattr(__builtins__, name) for name in %r}
# Models often end a program with print(); it is accepted and does nothing (stdout carries only the result).
SAFE["print"] = lambda *args, **kwargs: None
scope = {"__builtins__": SAFE, "math": math}
try:
    exec(compile(sys.stdin.read(), "<program>", "exec"), scope)
    value = scope.get("result")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        print(json.dumps({"error": "no_numeric_result"}))
    elif isinstance(value, float) and not math.isfinite(value):
        print(json.dumps({"error": "not_finite"}))
    else:
        print(json.dumps({"result": float(value)}))
except Exception as error:
    print(json.dumps({"error": type(error).__name__}))
""" % (sorted(SAFE_CALLS),)


def check(program):
    """None when the program may run, else the reason it is refused."""
    if not program or len(program) > MAX_PROGRAM:
        return "length"
    try:
        tree = ast.parse(program, mode="exec")
    except SyntaxError:
        return "syntax"
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED):
            return f"node_{type(node).__name__}"
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            return "private_name"
        if isinstance(node, ast.Attribute):
            if not (isinstance(node.value, ast.Name) and node.value.id == "math") or node.attr.startswith("_"):
                return "attribute"
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id not in SAFE_CALLS:
                return f"call_{func.id}"
            if not isinstance(func, (ast.Name, ast.Attribute)):
                return "call_target"
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and len(node.value) > 200:
            return "long_string"
    if not any(isinstance(n, (ast.Assign, ast.AugAssign)) and any(isinstance(t, ast.Name) and t.id == "result"
               for t in (n.targets if isinstance(n, ast.Assign) else [n.target])) for n in ast.walk(tree)):
        return "no_result"
    return None


def run(program):
    """{'result': float} or {'error': reason}. Never raises."""
    refused = check(program)
    if refused:
        return {"error": "refused_" + refused}
    try:
        done = subprocess.run([sys.executable, "-I", "-c", RUNNER], input=program, capture_output=True, text=True,
                              timeout=WALL_SECONDS)
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": "crashed" if done.returncode else "no_output"}
