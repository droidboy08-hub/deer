"""Build a distributable macOS .dmg for Deer.

  python3 tools/mac/build-dmg.py [--out <path.dmg>] [--no-build]

Creates a standalone Deer.app (with a native per-user profile launcher as
CFBundleExecutable so it works for any macOS user without hardcoded paths),
places it alongside an /Applications symlink, and packages a compressed UDZO
disk image in gecko/release-mac/.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import plistlib
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
GECKO = os.path.dirname(TOOLS)
BUILD = os.path.join(GECKO, 'build')
RELEASE_MAC = os.path.join(GECKO, 'release-mac')
LAUNCHER_SRC = os.path.join(HERE, 'deer-launcher.c')
LAUNCHER_BIN = os.path.join(HERE, 'bin', 'deer-launcher')

NAME = 'Deer'
BUNDLE_ID = 'io.github.droidboy08-hub.deer'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(cmd, what, cwd=GECKO):
    r = subprocess.run(cmd, cwd=cwd)
    if r.returncode:
        sys.exit('%s failed (exit %d): %s' % (what, r.returncode, ' '.join(cmd)))


def rebrand(setup, text):
    return setup.STOCK_NAME.sub(NAME, text).replace(setup.MAC_NAME, NAME)


def build_launcher():
    os.makedirs(os.path.dirname(LAUNCHER_BIN), exist_ok=True)
    clang = shutil.which('clang') or '/usr/bin/clang'
    run([clang, '-arch', 'arm64', '-O2', '-Wall', '-Wextra', '-o', LAUNCHER_BIN, LAUNCHER_SRC],
        'compile deer-launcher')


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description='Build Deer macOS .dmg')
    ap.add_argument('--out', default='', help='output .dmg path (default gecko/release-mac/Deer-<version>-macOS-arm64.dmg)')
    ap.add_argument('--no-build', action='store_true', help='skip node tools/build.mjs')
    ap.add_argument('--stage-only', action='store_true', help='stage Deer.app in dmg-root without running hdiutil')
    args = ap.parse_args()
    if sys.platform != 'darwin':
        sys.exit('macOS only')

    setup = load('setup_runtime', os.path.join(TOOLS, 'setup-runtime.py'))
    engine_paths = setup.engine_paths

    if not args.no_build:
        run([shutil.which('node') or 'node', 'tools/build.mjs'], 'the build')
    if not os.path.isfile(os.path.join(BUILD, 'chrome.manifest')):
        sys.exit('%s holds no chrome package: run  node tools/build.mjs  first' % BUILD)

    if not os.path.exists(engine_paths.ENGINE_EXE):
        sys.exit('missing engine: %s' % engine_paths.ENGINE_EXE)
    build_launcher()

    with open(os.path.join(GECKO, 'package.json'), encoding='utf-8') as f:
        version = json.load(f)['version']

    dmg_out = os.path.abspath(args.out) if args.out else os.path.join(
        RELEASE_MAC, f'Deer-{version}-macOS-arm64.dmg'
    )
    os.makedirs(os.path.dirname(dmg_out), exist_ok=True)

    dmg_root = os.path.join(RELEASE_MAC, 'work', 'dmg-root')
    if os.path.lexists(dmg_root):
        shutil.rmtree(dmg_root)
    os.makedirs(dmg_root, exist_ok=True)

    app_dir = os.path.join(dmg_root, f'{NAME}.app')
    print('staging %s -> %s' % (engine_paths.ENGINE_APP, app_dir))
    run(['/usr/bin/ditto', engine_paths.ENGINE_APP, app_dir], 'ditto')

    res = os.path.join(app_dir, 'Contents', 'Resources')
    macos = os.path.join(app_dir, 'Contents', 'MacOS')

    # Ensure runtime overlay and Deer icon are current inside staged bundle
    overlay = os.path.join(TOOLS, 'runtime-overlay')
    for folder, _dirs, files in os.walk(overlay):
        for name in files:
            if name == '.DS_Store' or name.startswith('._'):
                continue
            src = os.path.join(folder, name)
            dst = os.path.join(res, os.path.relpath(src, overlay))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)

    icns_src = os.path.join(HERE, 'bin', setup.MAC_ICON)
    if os.path.isfile(icns_src):
        shutil.copyfile(icns_src, os.path.join(res, setup.MAC_ICON))

    reporter = os.path.join(macos, 'crashreporter.app')
    if os.path.exists(reporter):
        parked = reporter + '.off'
        if os.path.isdir(parked) and not os.path.islink(parked):
            shutil.rmtree(parked)
        elif os.path.lexists(parked):
            os.remove(parked)
        os.rename(reporter, parked)

    # Real copy of chrome package inside Contents/Resources/vitre
    package = os.path.join(res, 'vitre')
    if os.path.islink(package) or os.path.isfile(package):
        os.remove(package)
    elif os.path.isdir(package):
        shutil.rmtree(package)
    shutil.copytree(BUILD, package)

    # Install native per-user profile launcher as CFBundleExecutable = "deer"
    launcher_dst = os.path.join(macos, 'deer')
    shutil.copyfile(LAUNCHER_BIN, launcher_dst)
    os.chmod(launcher_dst, 0o755)

    # Write browser/application.ini so Gecko uses ~/Library/Application Support/Deer/
    # instead of ~/Library/Application Support/Firefox/ (blocked by macOS TCC for third-party apps).
    stock_ini_path = os.path.join(res, 'application.ini')
    with open(stock_ini_path, 'r', encoding='utf-8') as f:
        ini_lines = f.read().splitlines()
    gecko_ver = '157.0'
    build_id = ''
    source_repo = 'https://hg.mozilla.org/releases/mozilla-release'
    source_stamp = ''
    app_id = '{ec8030f7-c20a-464f-9b0e-13a3a9e97384}'
    for line in ini_lines:
        if line.startswith('Version='):
            gecko_ver = line.split('=', 1)[1].strip()
        elif line.startswith('BuildID='):
            build_id = line.split('=', 1)[1].strip()
        elif line.startswith('SourceRepository='):
            source_repo = line.split('=', 1)[1].strip()
        elif line.startswith('SourceStamp='):
            source_stamp = line.split('=', 1)[1].strip()
        elif line.startswith('ID='):
            app_id = line.split('=', 1)[1].strip()
    browser_dir = os.path.join(res, 'browser')
    os.makedirs(browser_dir, exist_ok=True)
    with open(os.path.join(browser_dir, 'application.ini'), 'w', encoding='utf-8') as f:
        f.write(
            '[App]\n'
            'Vendor=Deer\n'
            'Name=Deer\n'
            'Profile=Deer\n'
            'RemotingName=deer\n'
            f'Version={gecko_ver}\n'
            f'BuildID={build_id}\n'
            f'SourceRepository={source_repo}\n'
            f'SourceStamp={source_stamp}\n'
            f'ID={app_id}\n\n'
            '[Gecko]\n'
            f'MinVersion={gecko_ver}\n'
            f'MaxVersion={gecko_ver}\n\n'
            '[XRE]\n'
            'EnableProfileMigrator=0\n\n'
            '[Crash Reporter]\n'
            'Enabled=0\n'
        )
    # Keep the stock Firefox User-Agent string when running under the Deer application.ini identity
    plat_dir = os.path.join(res, 'defaults', 'vitre-platform')
    os.makedirs(plat_dir, exist_ok=True)
    major = gecko_ver.split('.', 1)[0]
    with open(os.path.join(plat_dir, 'mac-ua.js'), 'w', encoding='utf-8') as f:
        f.write(
            f'pref("general.useragent.override", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:{major}.0) Gecko/20100101 Firefox/{major}.0");\n'
        )

    # Rebrand Info.plist without hardcoding a local user's XRE_PROFILE_PATH
    plist_path = os.path.join(app_dir, 'Contents', 'Info.plist')
    with open(plist_path, 'rb') as f:
        raw = f.read()
    info = plistlib.loads(raw)
    env = dict(info.get('LSEnvironment') or {})
    env.pop('XRE_PROFILE_PATH', None)
    env['MOZ_CRASHREPORTER_DISABLE'] = '1'
    info.update({
        'CFBundleName': NAME,
        'CFBundleDisplayName': NAME,
        'CFBundleIdentifier': BUNDLE_ID,
        'CFBundleShortVersionString': version,
        'CFBundleExecutable': 'deer',
        'LSEnvironment': env,
    })
    for k, v in list(info.items()):
        if isinstance(v, str) and setup.shown_string(k):
            info[k] = rebrand(setup, v)
    fmt = plistlib.FMT_BINARY if raw.startswith(b'bplist00') else plistlib.FMT_XML
    setup.write_checked(plist_path, plistlib.dumps(info, fmt=fmt, sort_keys=False), raw)

    # Rebrand InfoPlist.strings
    for lproj in sorted(os.listdir(res)):
        path = os.path.join(res, lproj, 'InfoPlist.strings')
        if not (lproj.endswith('.lproj') and os.path.isfile(path)):
            continue
        data, bom, encoding, text = setup.read_strings(path)
        new = text
        for k in ('CFBundleName', 'CFBundleDisplayName'):
            new = setup.strings_entry(k).sub(lambda m: m.group(1) + NAME + m.group(3), new)
        for k in sorted(set(setup.STRINGS_KEY.findall(new))):
            if setup.shown_string(k):
                new = setup.strings_entry(k).sub(lambda m: m.group(1) + rebrand(setup, m.group(2)) + m.group(3), new)
        if new != text:
            setup.write_checked(path, bom + new.encode(encoding), data)

    # Strip quarantine xattrs from the staged bundle
    files = setup.quarantined(app_dir)
    for i in range(0, len(files), 200):
        subprocess.run(['/usr/bin/xattr', '-d', '-s', 'com.apple.quarantine'] + files[i:i + 200], capture_output=True)

    # Standard drag-to-Applications symlink
    os.symlink('/Applications', os.path.join(dmg_root, 'Applications'))

    if args.stage_only:
        print(f'staged {app_dir}')
        return

    if os.path.exists(dmg_out):
        os.remove(dmg_out)

    print('creating %s' % dmg_out)
    run([
        '/usr/bin/hdiutil', 'create',
        '-volname', f'{NAME} {version}',
        '-srcfolder', dmg_root,
        '-ov',
        '-format', 'UDZO',
        '-imagekey', 'zlib-level=9',
        dmg_out,
    ], 'hdiutil create')

    digest = sha256_file(dmg_out)
    size = os.path.getsize(dmg_out)
    sums_path = dmg_out + '.sha256'
    with open(sums_path, 'w', encoding='utf-8') as f:
        f.write(f'{digest}  {os.path.basename(dmg_out)}\n')

    print(f'built {dmg_out} ({size} bytes, sha256: {digest})')


if __name__ == '__main__':
    main()
