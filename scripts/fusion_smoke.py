"""First contact with the real Autodesk Fusion: run one part script there and compare the solid with the built-in kernel.

    python scripts/fusion_smoke.py [port]

Open Fusion first and switch on its MCP server under Preferences > General > API. The script only makes temporary bodies and asks Fusion
for read-only execution: no document is changed and nothing is saved. It writes into a temporary workspace, not into yours.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("AUTOROBOT_HOME", tempfile.mkdtemp(prefix="autorobot-smoke-"))

from autorobot.cad import run as cad  # noqa: E402
from autorobot.cad.fusion_client import Fusion, FusionError  # noqa: E402
from autorobot.cad.guard import ScriptError  # noqa: E402
from autorobot.cad.meshes import solid  # noqa: E402

PART = '''
b = join(box(40, 30, 4), cyl(12, 20, at=(0, 0, 4)))
b = hole(b, at=(0, 0, 24), depth=24, d=3, fit="slide")
b = mount(b, "robotis/xc330-m288-t:output", at=(12, 0, 4), depth=4)
b = join(b, bar(30, 8, 3, at=(0, 0, 21), z=(0, 1, 0)), turn(box(6, 6, 10, at=(-14, 0, 4)), 30, about=(-14, 0, 0)))
interface("ground", at=(0, 0, 0), z=(0, 0, -1))
done(b, up="+z")
'''


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    try:
        print(f"Fusion found on port {Fusion(port).port}")
    except FusionError as e:
        print(f"No Fusion: {e}")
        return 2
    k = cad.make(PART, "kernel")
    print(f"kernel   {k.volume_mm3:10.2f} mm3  bbox {k.bbox}  {k.triangles} triangles  {k.seconds} s")
    try:
        f = cad.make(PART, "fusion", port=port)
    except (ScriptError, FusionError) as e:
        print(f"Fusion failed{f' at line {e.line} of the part script' if getattr(e, 'line', None) else ''}: {e}")
        return 1
    print(f"fusion   {f.volume_mm3:10.2f} mm3  bbox {[round(x, 3) for x in f.bbox]}  {f.triangles} triangles  {f.seconds} s")
    apart = (solid(k.mesh) - solid(f.mesh)).volume() + (solid(f.mesh) - solid(k.mesh)).volume()
    ok = abs(f.volume_mm3 - k.volume_mm3) < 0.005 * k.volume_mm3 and apart < 0.01 * k.volume_mm3
    print(f"difference between the two solids: {apart:.2f} mm3 ({'same part' if ok else 'NOT the same part'})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
