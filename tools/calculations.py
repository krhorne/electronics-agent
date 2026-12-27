"""Re-evaluate structured engineering calculations and cross-check them with simulation.

Each calculation states the engineering principle it applies, its numeric inputs,
an arithmetic expression and the claimed result. Python recomputes the expression
with a restricted evaluator (numbers, + - * / **, and a small math function set;
no attribute access, calls to arbitrary names or other Python). A calculation
may also name a simulation measurement and corner; the hand result and the
simulated value must then agree within the stated tolerance, otherwise the
analysis and the model disagree and the design cannot proceed.
"""
import ast
import math
import re

FUNCTIONS = {name: getattr(math, name) for name in (
    "sqrt", "log", "log10", "exp", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh",
    "tanh", "hypot", "radians", "degrees", "floor", "ceil")}
FUNCTIONS.update(abs=abs, min=min, max=max, db20=lambda x: 20 * math.log10(abs(x)),
                 db10=lambda x: 10 * math.log10(abs(x)), parallel=lambda *r: 1 / sum(1 / x for x in r))
CONSTANTS = {"pi": math.pi, "e": math.e, "k_B": 1.380649e-23, "q_e": 1.602176634e-19}
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,47}")
OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
       ast.Div: lambda a, b: a / b, ast.Pow: lambda a, b: a ** b, ast.USub: lambda a: -a, ast.UAdd: lambda a: a}
REQUIRED = {"id", "description", "principle", "inputs", "expression", "result", "unit"}
OPTIONAL = {"tolerance_rel", "check_against"}


def evaluate(expression, names):
    if not isinstance(expression, str) or len(expression) > 500:
        raise ValueError("expression must be a string of at most 500 characters")
    tree = ast.parse(expression, mode="eval")

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in names:
                return names[node.id]
            if node.id in CONSTANTS:
                return CONSTANTS[node.id]
            raise ValueError(f"unknown name {node.id!r}")
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 64:
                raise ValueError("exponent too large")
            return OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
            return OPS[type(node.op)](visit(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS
                and not node.keywords):
            return FUNCTIONS[node.func.id](*[visit(arg) for arg in node.args])
        raise ValueError(f"unsupported syntax {type(node).__name__}")

    value = visit(tree)
    if isinstance(value, complex) or not math.isfinite(value):
        raise ValueError("result is not a finite real number")
    return float(value)


def close(a, b, rel):
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-300)


def check(calculations, simulation=None):
    """Return (records, blockers). simulation is a tools.simulation summary or None."""
    if not isinstance(calculations, list) or not calculations:
        return [], ["Calculations must be a non-empty list of structured calculation objects"]
    records, blockers, results = [], [], {}
    for index, calc in enumerate(calculations):
        where = f"calculation[{index}]"
        if not isinstance(calc, dict):
            blockers.append(f"{where}: must be an object with {sorted(REQUIRED)}; prose-only calculations "
                            "cannot be re-verified")
            continue
        cid = calc.get("id")
        where = f"calculation {cid or index}"
        missing, extra = REQUIRED - set(calc), set(calc) - REQUIRED - OPTIONAL
        if missing or extra:
            blockers.append(f"{where}: missing {sorted(missing)} / unknown {sorted(extra)}")
            continue
        if not isinstance(cid, str) or not NAME.fullmatch(cid) or cid in results or cid in CONSTANTS:
            blockers.append(f"{where}: id must be a unique identifier")
            continue
        if not str(calc["principle"]).strip():
            blockers.append(f"{where}: state the engineering principle or source equation applied")
            continue
        inputs = calc["inputs"]
        if not isinstance(inputs, dict) or any(
                not NAME.fullmatch(k) or type(v) not in (int, float) or not math.isfinite(v)
                for k, v in inputs.items()):
            blockers.append(f"{where}: inputs must map identifiers to finite numbers")
            continue
        claimed = calc["result"]
        if type(claimed) not in (int, float) or not math.isfinite(claimed):
            blockers.append(f"{where}: result must be a finite number")
            continue
        rel = calc.get("tolerance_rel", 0.005)
        if type(rel) not in (int, float) or not 0 < rel <= 0.1:
            blockers.append(f"{where}: tolerance_rel must be in (0, 0.1]")
            continue
        try:
            computed = evaluate(calc["expression"], {**results, **inputs})
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError) as exc:
            blockers.append(f"{where}: expression could not be evaluated: {exc}")
            continue
        record = {"id": cid, "unit": calc["unit"], "claimed": claimed, "computed": computed,
                  "arithmetic_ok": close(computed, claimed, rel)}
        if not record["arithmetic_ok"]:
            blockers.append(f"{where}: claimed {claimed:g} {calc['unit']} but {calc['expression']} = "
                            f"{computed:g} (tolerance {rel:g})")
        results[cid] = computed
        target = calc.get("check_against")
        if target is not None:
            record["simulation"] = cross_check(where, computed, target, simulation, blockers)
        records.append(record)
    return records, blockers


def cross_check(where, computed, target, simulation, blockers):
    if not isinstance(target, dict) or set(target) - {"measure", "corner", "tolerance_rel"} or not {
            "measure", "corner", "tolerance_rel"} <= set(target):
        blockers.append(f"{where}: check_against needs measure, corner and tolerance_rel")
        return None
    rel = target["tolerance_rel"]
    if type(rel) not in (int, float) or not 0 < rel <= 0.5:
        blockers.append(f"{where}: check_against.tolerance_rel must be in (0, 0.5]")
        return None
    if not simulation:
        blockers.append(f"{where}: names simulation measure {target['measure']!r} but no simulation ran")
        return None
    measured = simulation.get("measures", {}).get(target["measure"], {}).get("values", {}).get(target["corner"])
    if measured is None:
        blockers.append(f"{where}: simulation has no value for {target['measure']!r} in corner "
                        f"{target['corner']!r}")
        return None
    agrees = close(computed, measured, rel)
    if not agrees:
        blockers.append(f"{where}: hand analysis {computed:g} disagrees with simulation {measured:g} "
                        f"({target['measure']} @ {target['corner']}) beyond {rel:g}; resolve the model "
                        "or the analysis before approval")
    return {"measure": target["measure"], "corner": target["corner"], "simulated": measured, "agrees": agrees}
