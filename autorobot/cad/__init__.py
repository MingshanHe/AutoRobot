"""Design tools. The model writes a short modelling script for a part; a design tool runs it and gives back a solid.

Two tools run the same script:
- kernel: the built-in geometry kernel. Needs no other program.
- fusion: Autodesk Fusion, through its MCP server. Only temporary bodies are made, so no document is changed.

Everything after that (assembly, simulation, print files) works on the solid and does not care which tool made it.
A new tool is one file `kit_<name>.py` with the eight primitives listed in kit_common.py and one entry in run.TOOLS.
"""
