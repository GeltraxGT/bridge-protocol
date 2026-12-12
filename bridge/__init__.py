"""Bridge Protocol: cross-service bridges with load limits, congestion
tolls, inspection closures, drawbridge openings, and resonance danger
from synchronised load. Simulation only; see CONTRACT.md and SPEC.md.
"""

from .core import (
    CLASSES,
    POLICIES,
    SCENARIOS,
    BridgeConfig,
    Vehicle,
    default_config,
    generate_demand,
)
from .sim import simulate

__all__ = [
    "CLASSES",
    "POLICIES",
    "SCENARIOS",
    "BridgeConfig",
    "Vehicle",
    "default_config",
    "generate_demand",
    "simulate",
]
