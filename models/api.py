"""Internal provider facade sharing the public compatibility API's configuration."""
import sys
from models.compat import ProviderAPI
sys.modules[__name__].__class__ = ProviderAPI
