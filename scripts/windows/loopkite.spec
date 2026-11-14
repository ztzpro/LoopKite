# One analysis and one COLLECT keep the two console applications on the same runtime.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_entry_point, copy_metadata

metadata, plugins = collect_entry_point("loopkite.plugins")
analysis = Analysis(
    [str(Path(SPECPATH) / "launcher.py")],
    hiddenimports=plugins,
    datas=(
        metadata
        + copy_metadata("loopkite-cli")
        + copy_metadata("loopkite-web")
        + collect_data_files("loopkite_web", includes=["static/*"])
        + collect_data_files("loopkite_medical", includes=["review.md"])
    ),
)
# Installer bookkeeping can include absolute paths to local wheels.
data = [item for item in analysis.datas if Path(item[0]).name != "direct_url.json"]
pyz = PYZ(analysis.pure)


def console(name):
    return EXE(
        pyz, analysis.scripts, [("X utf8", None, "OPTION")],
        name=name, exclude_binaries=True, console=True, upx=False,
    )


COLLECT(console("loopkite"), console("loopkite-web"), analysis.binaries, data, name="LoopKite", upx=False)
