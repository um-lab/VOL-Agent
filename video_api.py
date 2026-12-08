"""Stable provider API; implementations live in transport capability modules."""
import sys
from models.compat import ProviderAPI
sys.modules[__name__].__class__ = ProviderAPI
