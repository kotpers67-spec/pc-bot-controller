"""
Configuration module re-export for root-level and service access.
"""
from src.core.config import Settings, settings

config = settings

__all__ = ["Settings", "settings", "config"]
