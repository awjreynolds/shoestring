"""The one limit for free disk. Below it no heavy build starts, and the lead is told.

What runs goes on. Ask the garbage collector then what can go: loop/garbage.py.
"""

import shutil

FREE_GIB = 50


def low(place):
    """Whether the disk of a folder has less free space than a heavy build may find."""
    return shutil.disk_usage(place).free < FREE_GIB * 2**30
