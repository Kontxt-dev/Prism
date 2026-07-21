from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path
from types import ModuleType

from app.core.logging import get_logger

logger = get_logger(__name__)

_CACHE_DIR = Path(tempfile.gettempdir()) / "prism_scip_pb2"
_MODULE_NAME = "scip_pb2"


def load_scip_pb2() -> ModuleType:
    existing = sys.modules.get(_MODULE_NAME)
    if existing is not None:
        return existing
    try:
        from app.intelligence import scip_pb2  # type: ignore

        sys.modules[_MODULE_NAME] = scip_pb2
        return scip_pb2
    except Exception as exc:
        logger.info("scip.pb2_not_found", error=str(exc))
    return _generate_and_load()


def _generate_and_load() -> ModuleType:
    from grpc_tools import protoc

    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    proto_path = Path(__file__).with_name("scip_proto") / "scip.proto"
    if not proto_path.exists():
        msg = f"SCIP proto missing at {proto_path}"
        raise RuntimeError(msg)
    args = [
        "protoc",
        f"-I{proto_path.parent}",
        f"--python_out={_CACHE_DIR}",
        str(proto_path),
    ]
    result = protoc.main(args)
    if result != 0:
        msg = f"Failed to generate scip_pb2 (code={result})"
        raise RuntimeError(msg)
    pb2_path = _CACHE_DIR / "scip_pb2.py"
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, pb2_path)
    if spec is None or spec.loader is None:
        msg = "Failed to load scip_pb2 module"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module
