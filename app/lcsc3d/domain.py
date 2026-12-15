"""Target-independent domain records shared by import, models and exporters."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

D = Decimal
ZERO = D(0)


@dataclass(frozen=True)
class Extension:
    namespace: str
    version: str
    payload: str = '{}'
    required: bool = False


@dataclass(frozen=True, kw_only=True)
class Record:
    source_id: str = ''
    extensions: tuple[Extension, ...] = ()
    # Encoded unknown OPTIONAL wire fields; never interpreted as executable data.
    extra_json: str = '{}'


@dataclass(frozen=True)
class ModelPlacement(Record):
    """Requested model pose in local right-handed mm.

    New imports use source-anchor-zxy: subtract the source XY-centre/min-Z
    anchor, rotate, then translate. Original physical size is preserved.
    step-origin-zxy remains readable for historical direct-origin requests.
    The default convention and size field remain for historical IR readers.
    """
    position: tuple[Decimal, ...] = ()
    angles: tuple[Decimal, ...] = ()  # X, Y, Z degrees; applied Z then X then Y.
    size: tuple[Decimal, ...] = ()  # Unrotated XY dimensions, not scale factors.
    convention: str = 'center-bottom-zxy-uniform'


@dataclass(frozen=True)
class ModelAsset(Record):
    identifier: str = ''  # Actual file asset ID, distinct from a library record.
    name: str = ''
    format: str = 'STEP'
    sha256: str = ''
    reference_sha256: str = ''  # OBJ used for the placement anchor; does not assert geometry equivalence.
    bounds: tuple[Decimal, ...] = ()  # Legacy mm bounds; empty means unknown, never zero-sized.
    source_sha256: str = ''  # Original STEP if an export-ready scaled copy is used.


@dataclass(frozen=True)
class Model3D(Record):
    identifier: str = ''
    name: str = ''
    # Source placement is preserved in extensions until verified by an adapter.
    translation: tuple[Decimal, ...] = ()
    rotation: tuple[Decimal, ...] = ()
    scale: tuple[Decimal, ...] = ()
    placement: ModelPlacement | None = None
    asset_id: str = ''  # SHA-256 of an asset in Component.model_assets.
    # Row-major affine matrix: original resource mm -> footprint local mm.
    # Empty means unresolved, never identity. Exporters require resolved data.
    transform: tuple[Decimal, ...] = ()


@dataclass(frozen=True)
class Diagnostic(Record):
    domain: str = ''
    severity: str = 'error'
    code: str = ''
    message: str = ''
    primitive: str = ''