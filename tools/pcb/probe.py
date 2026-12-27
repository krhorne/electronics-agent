"""Read-only capability probe; run with each candidate Python interpreter."""
import importlib.util
import json
import sys

result = {"executable": sys.executable, "python": sys.version,
          "modules": {name: importlib.util.find_spec(name) is not None
                      for name in ("pcbnew", "kipy", "google", "pynng")}}
try:
    import pcbnew as p
    result["pcbnew_version"] = p.GetBuildVersion()
    result["module_path"] = p.__file__
    result["board_methods"] = [n for n in dir(p.BOARD) if any(s in n.lower() for s in ("net", "sync", "footprint"))]
    result["footprint_methods"] = [n for n in dir(p.FOOTPRINT) if any(s in n.lower() for s in ("path", "sheet", "lib", "uuid", "property"))]
    result["netlist_symbols"] = [n for n in dir(p) if any(s in n.lower() for s in ("netlist", "updater", "kiid_path"))]
    for name in ("SetPath", "SetSheetfile", "SetSheetname", "SetProperties", "GetBoundingBox", "GetCourtyard"):
        result[name] = getattr(p.FOOTPRINT, name, None).__doc__
    result["classes"] = {name: getattr(p, name).__doc__ for name in ("KIID_PATH", "BOARD_NETLIST_UPDATER") if hasattr(p, name)}
except Exception as exc:
    result["pcbnew_import_error"] = f"{type(exc).__name__}: {exc}"
print(json.dumps(result, indent=2))
