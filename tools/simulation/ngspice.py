"""Synchronous access to KiCad's bundled ngspice shared library.

ABI: ngspice src/include/ngspice/sharedspice.h.
One simulator instance per process: run each corner in its own worker process.
Only netlists produced and sanitised by tools.simulation.netlist are loaded, and
only whitelisted analysis commands are issued; never pass model text to command().
"""
import ctypes as c
import os
from pathlib import Path
import re


class Complex(c.Structure):
    _fields_ = [("real", c.c_double), ("imag", c.c_double)]


class Vector(c.Structure):
    _fields_ = [("name", c.c_char_p), ("type", c.c_int), ("flags", c.c_short),
                ("real", c.POINTER(c.c_double)), ("complex", c.POINTER(Complex)), ("length", c.c_int)]


# ngspice reports many analysis failures only on stderr while returning status 0.
FAILURE = re.compile(r"error|aborted|singular matrix|timestep too small|not found|"
                     r"unknown (?:model|subckt|device|parameter)|could not find|no such|"
                     r"not in circuit|failed|cannot|unable to", re.IGNORECASE)


def default_dll():
    """Locate ngspice.dll beside the validated kicad-cli executable."""
    from tools.kicad_cli import KiCad, host
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(prefix="electronics-ngspice-") as scratch:
        tool = KiCad(log=Path(scratch) / "kicad.jsonl")
    host.require(tool, "Simulation with the bundled ngspice")
    dll = host.ngspice(tool.executable)
    if not dll.is_file():
        raise ValueError(f"Bundled ngspice library missing: {dll}")
    return dll


class Spice:
    def __init__(self, dll_path=None):
        self.path = Path(dll_path or default_dll())
        self.messages = []
        self.exits = []
        if os.name == "nt":
            self.directory = os.add_dll_directory(str(self.path.parent))
        self.dll = c.CDLL(str(self.path))
        send = c.CFUNCTYPE(c.c_int, c.c_char_p, c.c_int, c.c_void_p)
        controlled = c.CFUNCTYPE(c.c_int, c.c_int, c.c_bool, c.c_bool, c.c_int, c.c_void_p)

        def output(message, ident, user):
            self.messages.append(message.decode("utf-8", errors="replace"))
            return 0

        def exited(status, immediate, quit, ident, user):
            self.exits.append({"status": status, "immediate": immediate, "quit": quit})
            return 0

        self.callbacks = [send(output), send(output), controlled(exited)]
        self.dll.ngSpice_Init.argtypes = [c.c_void_p] * 7
        self.dll.ngSpice_Init.restype = c.c_int
        self.dll.ngSpice_Circ.argtypes = [c.POINTER(c.c_char_p)]
        self.dll.ngSpice_Circ.restype = c.c_int
        self.dll.ngSpice_Command.argtypes = [c.c_char_p]
        self.dll.ngSpice_Command.restype = c.c_int
        self.dll.ngGet_Vec_Info.argtypes = [c.c_char_p]
        self.dll.ngGet_Vec_Info.restype = c.POINTER(Vector)
        self.dll.ngSpice_CurPlot.restype = c.c_char_p
        status = self.dll.ngSpice_Init(*self.callbacks, None, None, None, None)
        if status:
            raise RuntimeError(f"ngSpice_Init returned {status}")
        version = next((m for m in self.messages if "ngspice-" in m), "")
        self.version = re.search(r"ngspice-\S+", version).group(0) if version else "unknown"

    def _checked(self, label, start):
        failures = [m for m in self.messages[start:] if m.startswith("stderr") and FAILURE.search(m)]
        if failures or self.exits:
            raise RuntimeError(f"ngspice {label} failed: {failures[:8]} {self.exits}")

    def command(self, command):
        start = len(self.messages)
        status = self.dll.ngSpice_Command(command.encode("ascii"))
        if status:
            raise RuntimeError(f"ngspice command returned {status}: {command}")
        self._checked(command, start)

    def circuit(self, text):
        start = len(self.messages)
        lines = [line.encode("ascii") for line in text.splitlines()]
        values = (c.c_char_p * (len(lines) + 1))(*lines, None)
        status = self.dll.ngSpice_Circ(values)
        if status:
            raise RuntimeError(f"ngSpice_Circ returned {status}")
        self._checked("netlist load", start)

    def plot(self):
        return self.dll.ngSpice_CurPlot().decode("ascii")

    def vector(self, name):
        pointer = self.dll.ngGet_Vec_Info(name.encode("ascii"))
        if not pointer:
            raise ValueError(f"No ngspice vector {name}")
        v = pointer.contents
        if v.length < 1:
            raise ValueError(f"Empty ngspice vector {name}")
        if v.complex:
            return [complex(v.complex[i].real, v.complex[i].imag) for i in range(v.length)]
        if v.real:
            return [v.real[i] for i in range(v.length)]
        raise ValueError(f"No data for vector {name}")
