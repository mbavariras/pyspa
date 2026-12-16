"""PySPA — phase-frame distribution-network analysis workbench.

Public API:
    from pyspa import Feeder          # the OpenDSS-native feeder model
    from pyspa.app import main        # launch the desktop GUI
"""
from __future__ import annotations

__version__ = "0.1.0"

from .model import Feeder

__all__ = ["Feeder", "__version__"]
