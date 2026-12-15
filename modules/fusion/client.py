"""The Fusion client now lives in the core, where the design tools use it too. This name stays for this module and for copies of it."""
from autorobot.cad import fusion_client as _core
from autorobot.cad.fusion_client import RUN_TIMEOUT, FusionError

PORTS = list(_core.PORTS)

__all__ = ["Fusion", "FusionError", "PORTS", "RUN_TIMEOUT"]


class Fusion(_core.Fusion):
    def __init__(self, port: int = 0):
        super().__init__(port, PORTS)
