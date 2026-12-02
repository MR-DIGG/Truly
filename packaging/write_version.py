"""Writes packaging/truly_version.py and the Windows version resource for the build.

    python packaging/write_version.py <build number> <commit sha>
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
n, sha = int(sys.argv[1]), sys.argv[2][:7]
version = f"1.0.{n}"
(HERE / "truly_version.py").write_text(f'VERSION = "{version} ({sha})"\n', encoding="utf-8")
(HERE / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=(1, 0, {n}, 0), prodvers=(1, 0, {n}, 0), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('ProductName', 'Truly'),
      StringStruct('FileDescription', 'Truly - local desktop assistant'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('ProductVersion', '{version} ({sha})'),
      StringStruct('InternalName', 'Truly'),
      StringStruct('OriginalFilename', 'Truly.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")
print("version", version, sha)
