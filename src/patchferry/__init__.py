"""PatchFerry: verified Git checkpoints and local ownership for interrupted coding tasks.

The command-line interface is the supported surface: run `patchferry --help`.
"""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("patchferry")
except PackageNotFoundError:  # running from a source checkout
    __version__ = "0+unknown"
