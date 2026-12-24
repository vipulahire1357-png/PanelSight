"""Phase 2 spatial engine exceptions. Independent of Django and ABBY."""
from __future__ import annotations


class SpatialError(Exception):
    """Base class for spatial intelligence errors."""
    code = "spatial_error"


class SpatialInputError(SpatialError):
    """Input evidence is malformed or violates a contract invariant."""
    code = "spatial_input_invalid"


class SpatialConfigError(SpatialError):
    """Configuration is invalid."""
    code = "spatial_config_invalid"


class ReferenceMismatchError(SpatialError):
    """A slot model was used with evidence from a different Golden Reference or version."""
    code = "reference_mismatch"


class IntegrityError(SpatialError):
    """A stored model's integrity hash does not match its content."""
    code = "integrity_mismatch"
