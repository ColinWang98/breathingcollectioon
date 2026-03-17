import os
import sys


if getattr(sys, "frozen", False):
    base_dir = getattr(sys, "_MEIPASS", "")
    if base_dir:
        vendor_stdlib = os.path.join(base_dir, "vendor_stdlib")
        if vendor_stdlib not in sys.path:
            sys.path.insert(0, vendor_stdlib)
        os.environ.setdefault("TCL_LIBRARY", os.path.join(base_dir, "tcl", "tcl8.6"))
        os.environ.setdefault("TK_LIBRARY", os.path.join(base_dir, "tcl", "tk8.6"))
