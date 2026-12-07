import sys

if sys.platform == "win32":
    from .process_win import *
else:
    from .process_lin import *
