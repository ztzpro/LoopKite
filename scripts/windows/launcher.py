"""Console entry points for the two PyInstaller executables."""

import multiprocessing
import sys
from pathlib import Path

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from loopkite_update import hold_runtime

    hold_runtime(Path(sys.executable).resolve().parent)
    if Path(sys.executable).stem.lower() == "loopkite-web":
        from loopkite_web.__main__ import main
    else:
        from loopkite_cli.__main__ import main

    main()
