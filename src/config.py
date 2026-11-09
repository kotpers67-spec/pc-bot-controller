"""
Configuration module re-export for root-level src.config access.
"""
from src.core.config import Settings, settings

__all__ = ["Settings", "settings"]
