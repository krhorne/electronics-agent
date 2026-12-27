"""Typed measurements over retained ngspice vectors, evaluated in Python.

Measurements are deliberately a closed set, not free-form expressions, so every
pass/fail result is reproducible from the retained vectors.
"""
import cmath
import math

ANALYSIS_KINDS = {
    "op": {"value"},
    "tran": {"max", "min", "final", "value_at", "peak_to_peak"},
    "ac": {"gain_db_at", "phase_deg_at", "peak_gain_db", "frequency_at_gain_db", "magnitude_at"},
    "noise": {"output_noise_vrms", "input_noise_vrms", "output_noise_density_at"},
}


def signal_vectors(signal, nodes, instances):
    """Return the ngspice vector names (plus sign) that compose a signal."""
    if not isinstance(signal, dict):
        raise ValueError("Measurement signal must be an object")
    if set(signal) <= {"voltage", "reference"} and "voltage" in signal:
        terms = []
        for key, sign in (("voltage", 1), ("reference", -1)):
            net = signal.get(key)
            if net is None:
                continue
            if net not in nodes:
                raise ValueError(f"Measurement names unknown net {net!r}")
            if nodes[net] != "0":
                terms.append((f"v({nodes[net]})", sign))
        return terms
    if set(signal) == {"current"}:
        return [(f"{str(signal['current']).lower()}#branch", -1)]
    if set(signal) == {"device", "parameter"}:
        instance = instances.get(signal["device"])
        if instance is None:
            raise ValueError(f"Device signal names unmodelled component {signal['device']!r}")
        if not str(signal["parameter"]).isalnum():
            raise ValueError("Device parameter must be alphanumeric")
        return [(f"@{instance.lower()}[{str(signal['parameter']).lower()}]", 1)]
    raise ValueError(f"Unsupported signal {signal!r}; use voltage[/reference], current or device/parameter")


def combine(terms, vectors, length):
    total = [0] * length
    for name, sign in terms:
        data = vectors[name]
        if len(data) != length:
            raise ValueError(f"Vector {name} length mismatch")
        total = [t + sign * v for t, v in zip(total, data)]
    return total


def interpolate(xs, ys, x, *, log_x=False):
    if not xs[0] <= x <= xs[-1]:
        raise ValueError(f"Measurement point {x} lies outside the simulated range {xs[0]}..{xs[-1]}")
    for i in range(1, len(xs)):
        if xs[i] >= x:
            x0, x1 = xs[i - 1], xs[i]
            if x1 == x0:
                return ys[i]
            if log_x:
                t = (math.log(x) - math.log(x0)) / (math.log(x1) - math.log(x0))
            else:
                t = (x - x0) / (x1 - x0)
            return ys[i - 1] + t * (ys[i] - ys[i - 1])
    return ys[-1]


def window(xs, ys, measure):
    lo, hi = measure.get("from", xs[0]), measure.get("to", xs[-1])
    picked = [(x, y) for x, y in zip(xs, ys) if lo <= x <= hi]
    if not picked:
        raise ValueError(f"Measurement window {lo}..{hi} contains no simulated points")
    return picked


def db(value):
    magnitude = abs(value)
    return -math.inf if magnitude == 0 else 20 * math.log10(magnitude)


def evaluate(measure, data, nodes, instances):
    """Evaluate one measurement in one corner. Returns a float."""
    kind, analysis = measure["kind"], data["type"]
    if kind not in ANALYSIS_KINDS[analysis]:
        raise ValueError(f"Measurement kind {kind!r} is not valid for {analysis} analysis")
    vectors, xs = data["vectors"], data.get("x")
    if analysis == "noise":
        if kind == "output_noise_vrms":
            return vectors["onoise_total"][0]
        if kind == "input_noise_vrms":
            return vectors["inoise_total"][0]
        return interpolate(xs, vectors["onoise_spectrum"], measure["at"], log_x=True)
    terms = signal_vectors(measure["signal"], nodes, instances)
    length = 1 if analysis == "op" else len(xs)
    y = combine(terms, vectors, length)
    if analysis == "ac" and measure.get("relative_to"):
        ref = combine(signal_vectors(measure["relative_to"], nodes, instances), vectors, length)
        if any(r == 0 for r in ref):
            raise ValueError("relative_to signal is zero at a simulated frequency")
        y = [a / b for a, b in zip(y, ref)]
    if analysis == "op":
        return float(y[0].real if isinstance(y[0], complex) else y[0])
    if analysis == "tran":
        real = [v.real if isinstance(v, complex) else v for v in y]
        if kind == "value_at":
            return interpolate(xs, real, measure["at"])
        if kind == "final":
            return real[-1]
        values = [v for _, v in window(xs, real, measure)]
        return {"max": max(values), "min": min(values), "peak_to_peak": max(values) - min(values)}[kind]
    complex_y = [complex(v) for v in y]
    if kind == "magnitude_at":
        return abs(interpolate(xs, complex_y, measure["at"], log_x=True))
    if kind == "gain_db_at":
        return db(interpolate(xs, complex_y, measure["at"], log_x=True))
    if kind == "phase_deg_at":
        return math.degrees(cmath.phase(interpolate(xs, complex_y, measure["at"], log_x=True)))
    gains = [db(v) for v in complex_y]
    if kind == "peak_gain_db":
        return max(g for _, g in window(xs, gains, measure))
    level = measure["level_db"] + (gains[0] if measure.get("relative_to_start", True) else 0)
    for i in range(1, len(xs)):
        a, b = gains[i - 1] - level, gains[i] - level
        if a == 0:
            return xs[i - 1]
        if a * b < 0:
            t = a / (a - b)
            return math.exp(math.log(xs[i - 1]) + t * (math.log(xs[i]) - math.log(xs[i - 1])))
    raise ValueError(f"Gain never crosses {level:.4f} dB in the simulated band")


def check_bounds(measure):
    if not {"id", "analysis", "kind", "unit", "requirement"} <= set(measure):
        raise ValueError("Each measurement needs id, analysis, kind, unit and requirement")
    if "min" not in measure and "max" not in measure:
        raise ValueError(f"Measurement {measure['id']}: give a min and/or max acceptance bound")
    for key in ("min", "max", "at", "from", "to", "level_db"):
        if key in measure and (not isinstance(measure[key], (int, float)) or isinstance(measure[key], bool)
                               or not math.isfinite(measure[key])):
            raise ValueError(f"Measurement {measure['id']}: {key} must be a finite number")
    if "min" in measure and "max" in measure and measure["min"] > measure["max"]:
        raise ValueError(f"Measurement {measure['id']}: min exceeds max")


def within(measure, value):
    return ((("min" not in measure) or value >= measure["min"])
            and (("max" not in measure) or value <= measure["max"]))
