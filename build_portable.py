"""Build a self-contained Windows x64 folder using the source project's Python."""
import os
import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path
from azur_promilia_version import RELEASE_NAME as NAME, VERSION

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / '.cache'
WORK = CACHE / 'portable-build'
BUNDLE = WORK / 'dist' / NAME


def version_resource():
    from PyInstaller.utils.win32 import versioninfo as vi
    number = tuple(map(int, VERSION.split('.'))) + (0, 0)
    fields = {
        'FileDescription': NAME, 'ProductName': NAME,
        'InternalName': NAME, 'OriginalFilename': NAME + '.exe',
        'FileVersion': VERSION, 'ProductVersion': VERSION,
    }
    info = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=number, prodvers=number, OS=0x40004, fileType=1),
        kids=[
            vi.StringFileInfo([vi.StringTable('080404B0', [
                vi.StringStruct(key, value) for key, value in fields.items()
            ])]),
            vi.VarFileInfo([vi.VarStruct('Translation', [2052, 1200])]),
        ],
    )
    path = WORK / 'version.txt'
    path.write_text(str(info), encoding='utf-8')
    return path

def make_icon(target):
    from PIL import Image, ImageDraw
    im = Image.new('RGBA', (512, 512))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((8, 8, 503, 503), 116, fill='#0d2532')
    # Three wind strokes, with a star above the leading edge.
    for x, y, length, color in [(107, 183, 216, '#94ffda'), (74, 260, 340, '#52eaba'), (115, 337, 225, '#32b884')]:
        points = []
        for i in range(length):
            t = i / (length - 1)
            points.append((x+i, y + 35 * (1 - 2*t) ** 3))
        draw.line(points, width=38, fill=color)
        for px, py in (points[0], points[-1]):
            draw.ellipse((px-19, py-19, px+19, py+19), fill=color)
    draw.polygon([(391,65),(405,112),(448,128),(405,142),(391,188),(376,142),(332,128),(376,112)],fill='#fff0b7')
    im.save(target, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


def build():
    os.chdir(ROOT)
    WORK.mkdir(parents=True, exist_ok=True)
    temp = WORK / 'tmp'
    temp.mkdir(exist_ok=True)
    os.environ.update(TMP=str(temp), TEMP=str(temp), PYTHONDONTWRITEBYTECODE='1',
                      PYINSTALLER_CONFIG_DIR=str(CACHE / 'freeze-config'))
    # Do not resolve DLLs from unrelated SDKs or other Codex runtime versions.
    windows = Path(os.environ['SystemRoot'])
    os.environ['PATH'] = os.pathsep.join(map(str, (sys.base_prefix, Path(sys.base_prefix)/'DLLs',
                                                  windows/'System32', windows)))
    paths = [str(CACHE / 'freeze-tools'), str(ROOT / '.deps')]
    sys.path[:0] = paths
    os.environ['PYTHONPATH'] = os.pathsep.join(paths)
    # Tk cannot always read its scripts directly from a WindowsApps folder.
    tcl = Path(sys.base_prefix) / 'tcl'
    if 'WindowsApps' in tcl.parts:
        tcl = CACHE / 'tcl' / tcl.parts[tcl.parts.index('WindowsApps')+1]
    if not (tcl / 'tcl8.6/init.tcl').is_file():
        raise RuntimeError('Start the source version once to prepare its Tcl/Tk cache.')
    os.environ.update(TCL_LIBRARY=str(tcl / 'tcl8.6'), TK_LIBRARY=str(tcl / 'tk8.6'))
    from PyInstaller.__main__ import run
    icon = WORK / (NAME + '.ico')
    make_icon(icon)
    # The editable fan sprite is used only to bake burst.png in the HUD project.
    sprites = ('zero-both.png', 'off-base.png', 'stack-base.png', 'stack-fill.png',
               'breath-base.png', 'breath-fill.png', 'burst.png',
               'icona_chargeicon_hr1.png', 'layout.json')
    unused = ('PIL.AvifImagePlugin', 'PIL.WebPImagePlugin', 'PIL.ImageCms',
              'PIL.ImageTk', 'PIL.ImageMath', 'PIL.ImageShow', 'PIL.ImageQt')
    run([
        '--clean', '--noconfirm', '--windowed', '--onedir', '--noupx', '--name', NAME,
        '--distpath', str(WORK / 'dist'), '--workpath', str(WORK / 'work'),
        '--specpath', str(WORK), '--paths', str(ROOT / '.deps'),
        '--version-file', str(version_resource()),
        '--additional-hooks-dir', str(ROOT / 'packaging_hooks'),
        '--icon', str(icon), '--add-data', f'{icon};.',
        '--add-data', f'{ROOT / "templates_native"};templates_native',
        '--add-data', f'{ROOT / "templates_16x9"};templates_16x9',
        *[arg for name in sprites for arg in ('--add-data', f'{ROOT / "lumi" / name};lumi')],
        *[arg for module in unused for arg in ('--exclude-module', module)],
        '--hidden-import', 'windows_capture.windows_capture',
        '--exclude-module', 'matplotlib', '--exclude-module', 'scipy',
        '--exclude-module', 'IPython', '--exclude-module', 'pytest',
        '--exclude-module', 'pandas', '--exclude-module', 'setuptools',
        str(ROOT / 'azur_promilia_overlay.py'),
    ])
    # Retain NumPy's license and package metadata, omit installer records from the build.
    for metadata in (BUNDLE / '_internal').glob('numpy-*.dist-info'):
        for name in ('DELVEWHEEL', 'INSTALLER', 'REQUESTED', 'WHEEL', 'RECORD', 'entry_points.txt'):
            (metadata / name).unlink(missing_ok=True)
    licenses = BUNDLE / '_internal' / 'licenses'
    licenses.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', licenses / 'Python.txt')
    shutil.copyfile(tcl / 'tk8.6/license.terms', licenses / 'Tk.txt')
    for fname in ['LICENSE.txt','LICENSE-3RD-PARTY.txt']:
        shutil.copyfile(ROOT / '.deps/cv2' / fname, licenses / ('OpenCV-'+fname))
    for package in ('numpy', 'pillow', 'windows-capture', 'pyinstaller', 'charset-normalizer'):
        if package == 'charset-normalizer' and not (BUNDLE / '_internal/charset_normalizer').exists():
            continue
        dist = distribution(package)
        for entry in dist.files or []:
            if '.dist-info/' in str(entry) and entry.stem.lower() in ('license','licence','copying'):
                shutil.copyfile(dist.locate_file(entry), licenses / f'{package}-{entry.stem}.txt')
    shutil.copytree(ROOT / 'audio', BUNDLE / 'audio')
    shutil.copyfile(ROOT / 'azur_promilia_settings.json', BUNDLE / 'azur_promilia_settings.json')
    readme = (ROOT / 'portable-readme.txt').read_text(encoding='utf-8')
    (BUNDLE / '使用说明.txt').write_text(readme, encoding='utf-8-sig', newline='\r\n')
    print('Built:', BUNDLE)

if __name__ == '__main__':
    build()
