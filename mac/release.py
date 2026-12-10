#!/usr/bin/env python3
"""Build, inspect, install or roll back a paired-source local Mimi package."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys

MAC = Path(__file__).resolve().parent
DMG_DESIGN = MAC / 'dmg-design'
FINDER_PATH = '/opt/homebrew/opt/node@22/bin:/usr/local/opt/node@22/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'
DEFAULT_HOME = Path.home()/'Library/Application Support/Mimi'
# Host deployment aliases, never portable app resources. Targets are pinned too:
# an unexpected link at a familiar path must not be silently discarded.
HOST_ALIASES = {
    'backend/vps/opt-assisthub/intelligence-production/current':
        '/opt/assisthub/intelligence-production/releases/59b4a96bda207155',
    'backend/vps/opt-assisthub/intelligence-v2/current':
        '/opt/assisthub/intelligence-v2/releases/72ee25fc03747995',
}


def run(argv, env=None):
    p = subprocess.run([str(a) for a in argv], env=env, text=True, capture_output=True)
    if p.returncode: raise ValueError('command_failed: ' + str(argv[0]) + ': ' + p.stderr.strip()[-1000:])
    return p.stdout.strip()


def tree_entries(root):
    root = Path(root)
    result = []
    def fail(error): raise error
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        dirs.sort(); files.sort()
        for name in dirs + files:
            p = Path(directory)/name; rel = p.relative_to(root).as_posix()
            if p.is_symlink(): result.append([rel, 'link', os.readlink(p)])
            elif p.is_dir(): result.append([rel, 'directory'])
            elif p.is_file():
                h = hashlib.sha256()
                with p.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024*1024), b''): h.update(chunk)
                result.append([rel, 'file', h.hexdigest()])
            else: raise ValueError('unsupported_source_file: '+rel)
    return result


def digest_entries(entries, canonical=False):
    if canonical: entries = sorted(entries)
    raw = json.dumps(entries, separators=(',', ':'), ensure_ascii=True).encode()
    return hashlib.sha256(raw).hexdigest(), len(entries)


def digest_tree(root):
    return digest_entries(tree_entries(root))


def source_export_plan(source):
    source = Path(source).resolve(strict=True)
    entries = tree_entries(source)
    omitted = []
    omitted_paths = []
    for entry in entries:
        rel, kind, *value = entry
        if '.git' in Path(rel).parts: raise ValueError('git_metadata_in_source')
        # Exclude historical top-level deliveries/ archives (which may nest old unsigned
        # binaries rejected by Apple Notarization) while keeping full input_tree_sha256 provenance.
        if rel == 'deliveries' or rel.startswith('deliveries/'):
            omitted_paths.append(entry)
            continue
        if kind != 'link': continue
        target = value[0]
        if rel in HOST_ALIASES:
            if target != HOST_ALIASES[rel]: raise ValueError('unexpected_host_alias: '+rel)
            omitted.append(entry)
            continue
        try:
            resolved = (source/rel).resolve(strict=True)
        except (OSError, RuntimeError) as e:
            raise ValueError('unsafe_source_link: '+rel) from e
        if Path(target).is_absolute() or not resolved.is_relative_to(source):
            raise ValueError('unsafe_source_link: '+rel)
        # A portable link must not depend on an alias that will be removed.
        cursor = source/rel
        seen = set()
        while cursor.is_symlink():
            if cursor in seen: raise ValueError('unsafe_source_link: '+rel)
            seen.add(cursor)
            if cursor.relative_to(source).as_posix() in HOST_ALIASES:
                raise ValueError('unsafe_source_link: '+rel)
            cursor = Path(os.path.normpath(cursor.parent/os.readlink(cursor)))
    excluded = {tuple(e) for e in omitted + omitted_paths}
    exported = [entry for entry in entries if tuple(entry) not in excluded]
    return entries, exported, sorted(omitted), sorted(omitted_paths)


def _derivation_record(original, omitted, omitted_paths):
    rec = {'policy':'mac-host-aliases-v1',
           'input_tree_sha256':digest_entries(original, True)[0],
           'input_entries':len(original), 'omitted_symlinks':omitted}
    if omitted_paths:
        rec['policy'] = 'mac-host-aliases-v2'
        rec['omitted_paths'] = omitted_paths
    return rec


def export_source(source, output):
    source = Path(source).resolve(strict=True); output = Path(output).absolute()
    if output.exists() or output.is_symlink(): raise ValueError('output_already_exists')
    if source == output or source in output.resolve().parents: raise ValueError('output_inside_source')
    original, exported, omitted, omitted_paths = source_export_plan(source)
    output.mkdir(parents=True)
    # Copy bytes/modes only: Finder/resource-fork metadata is not source identity.
    # Never dereference links or copy host filesystem attributes into the bundle.
    for rel, kind, *value in exported:
        src = source/rel; dst = output/rel
        if kind == 'directory': dst.mkdir()
        elif kind == 'link': dst.symlink_to(value[0])
        else:
            shutil.copyfile(src, dst)
            shutil.copymode(src, dst)
    if tree_entries(source) != original or digest_entries(tree_entries(output), True) != digest_entries(exported, True):
        raise ValueError('source_changed_during_export')
    return _derivation_record(original, omitted, omitted_paths)


def verify_derivation(source, derivation):
    entries, _, omitted, omitted_paths = source_export_plan(source)
    if omitted or omitted_paths: raise ValueError('packaged_host_alias')
    if derivation is None: return  # Existing unfiltered manifests remain readable.
    if not isinstance(derivation, dict) or derivation.get('policy') not in ('mac-host-aliases-v1', 'mac-host-aliases-v2'):
        raise ValueError('source_derivation_mismatch')
    removed = derivation.get('omitted_symlinks')
    if not isinstance(removed, list) or any(e not in [[p, 'link', t] for p,t in HOST_ALIASES.items()] for e in removed):
        raise ValueError('source_derivation_mismatch')
    if removed != sorted(removed) or len({e[0] for e in removed}) != len(removed) or any((source/e[0]).exists() or (source/e[0]).is_symlink() for e in removed):
        raise ValueError('source_derivation_mismatch')
    removed_paths = derivation.get('omitted_paths', []) if derivation.get('policy') == 'mac-host-aliases-v2' else []
    if derivation.get('policy') == 'mac-host-aliases-v1' and 'omitted_paths' in derivation:
        raise ValueError('source_derivation_mismatch')
    if not isinstance(removed_paths, list) or any(not isinstance(e, list) or len(e) < 2 or not (e[0] == 'deliveries' or str(e[0]).startswith('deliveries/')) for e in removed_paths):
        raise ValueError('source_derivation_mismatch')
    if removed_paths != sorted(removed_paths) or len({e[0] for e in removed_paths}) != len(removed_paths) or any((source/e[0]).exists() or (source/e[0]).is_symlink() for e in removed_paths):
        raise ValueError('source_derivation_mismatch')
    digest, count = digest_entries(entries + removed + removed_paths, True)
    if digest != derivation.get('input_tree_sha256') or count != derivation.get('input_entries'):
        raise ValueError('source_derivation_mismatch')


def kernel_commit(source):
    path = source/'backend/deploy/mimi_cli/native_prepare.py'
    if not path.is_file(): return None
    tree = ast.parse(path.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'COMMIT' for t in node.targets):
            try: return ast.literal_eval(node.value)
            except (ValueError, TypeError): return None
    return None


def app_info(app):
    binary = app/'Contents/MacOS/Mimi'
    plist = plistlib.loads((app/'Contents/Info.plist').read_bytes())
    arch = run(['/usr/bin/lipo','-archs',binary])
    lines = run(['/usr/bin/otool','-l',binary]).splitlines()
    minimum = None
    for i, line in enumerate(lines):
        if line.strip() in ('cmd LC_BUILD_VERSION','cmd LC_VERSION_MIN_MACOSX'):
            for item in lines[i+1:i+8]:
                parts = item.strip().split()
                if len(parts) == 2 and parts[0] in ('minos','version'):
                    minimum = parts[1]; break
            if minimum: break
    if minimum is None: raise ValueError('binary_minimum_macos_not_found')
    return {'architecture':arch.split(), 'minimum_macos_binary':minimum,
            'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
            'bundle_version':plist.get('CFBundleShortVersionString'),
            'bundle_identifier':plist.get('CFBundleIdentifier'), 'test_home':plist.get('MimiHome')}


def check_package(package):
    package=Path(package).resolve(strict=True); app=package/'Mimi.app'; source=app/'Contents/Resources/source'
    manifest=json.loads((package/'release-manifest.json').read_text())
    if manifest.get('kind') != 'paired-source-runtime-setup-required' or not (source/'backend/deploy/mimi_cli/mimi_harness.py').is_file() or not (source/'frontend/server/app.py').is_file() or not (source/'requirements-convergence.txt').is_file():
        raise ValueError('complete_paired_source_required')
    if manifest.get('kernel_commit') != kernel_commit(source) or manifest.get('requirements') != (source/'requirements-convergence.txt').read_text(): raise ValueError('package_runtime_metadata_mismatch')
    verify_derivation(source, manifest.get('source_derivation'))
    digest,count=digest_tree(source)
    if digest != manifest.get('source_tree_sha256') or count != manifest.get('source_entries') or app_info(app) != manifest.get('app'):
        raise ValueError('packaged_source_or_binary_metadata_mismatch')
    for name, digest in manifest.get('tools_sha256', {}).items():
        if name not in ('Mimi.swift','build.sh','install.py','setup_runtime.sh','release.py','tools.py','tool-help.html','verify_tools.py') or hashlib.sha256((package/'mac'/name).read_bytes()).hexdigest() != digest: raise ValueError('package_tool_mismatch')
    if len(manifest.get('tools_sha256', {})) != 8: raise ValueError('package_tool_manifest_missing')
    run(['/usr/bin/codesign','--verify','--deep','--strict',app])
    return manifest


def _cua_driver_bundle_module(source=None):
    candidates = []
    if source is not None:
        src = Path(source)
        candidates.append(src / 'backend/deploy/mimi_cli/cua_driver_bundle.py')
        candidates.append(src / 'deploy/mimi_cli/cua_driver_bundle.py')
    # Support packaged macOS release (<pkg>/Mimi.app/Contents/Resources/source/...),
    # paired release repository (<repo>/backend/deploy/...), and canonical checkout (<repo>/deploy/...).
    candidates.extend([
        MAC.parent / 'Mimi.app/Contents/Resources/source/backend/deploy/mimi_cli/cua_driver_bundle.py',
        MAC.parent / 'Mimi.app/Contents/Resources/source/deploy/mimi_cli/cua_driver_bundle.py',
        MAC.parent / 'backend/deploy/mimi_cli/cua_driver_bundle.py',
        MAC.parent / 'deploy/mimi_cli/cua_driver_bundle.py',
    ])
    for path in candidates:
        if path.is_file():
            import importlib.util
            spec = importlib.util.spec_from_file_location('mimi_cua_driver_bundle', path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _find_dmgbuild(explicit=None):
    if explicit:
        p = Path(explicit).expanduser().resolve(strict=True)
        if not p.is_file() or not os.access(p, os.X_OK):
            raise ValueError('dmgbuild_not_executable')
        return [str(p)]
    found = shutil.which('dmgbuild')
    if found:
        return [found]
    for candidate in (
        Path(sys.executable).resolve().parent / 'dmgbuild',
        Path('/opt/homebrew/bin/dmgbuild'),
        Path('/usr/local/bin/dmgbuild'),
        Path.home() / '.local/bin/dmgbuild',
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]
    probe = subprocess.run([sys.executable, '-m', 'dmgbuild', '--help'], capture_output=True, text=True)
    if probe.returncode == 0:
        return [sys.executable, '-m', 'dmgbuild']
    return None


def build_zip(package, zip_output):
    package = Path(package).resolve(strict=True)
    manifest = check_package(package)
    zip_output = Path(zip_output).expanduser().absolute()
    if zip_output.exists() or zip_output.is_symlink():
        raise ValueError('zip_output_already_exists')
    zip_output.parent.mkdir(parents=True, exist_ok=True)
    app = package / 'Mimi.app'
    tmp = zip_output.with_name('.' + zip_output.name + '.' + os.urandom(6).hex() + '.tmp.zip')
    try:
        run(['/usr/bin/ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', app, tmp])
        os.replace(tmp, zip_output)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        'artifact_kind': 'macos-arm64-zip',
        'zip_path': str(zip_output),
        'zip_sha256': file_sha256(zip_output),
        'zip_bytes': zip_output.stat().st_size,
        'architecture': manifest['app']['architecture'],
        'signing': manifest['signing'],
        'notarized': bool(manifest.get('notarized', False)),
        'app': manifest['app'],
    }


def verify_dmg(dmg_path, expected_manifest=None):
    dmg_path = Path(dmg_path).expanduser().resolve(strict=True)
    if not dmg_path.is_file():
        raise ValueError('dmg_not_found')
    run(['/usr/bin/hdiutil', 'verify', dmg_path])
    attach_xml = subprocess.run(
        ['/usr/bin/hdiutil', 'attach', '-readonly', '-nobrowse', '-noverify', '-noautoopen', '-plist', str(dmg_path)],
        capture_output=True,
        check=False,
    )
    if attach_xml.returncode != 0:
        raise ValueError('dmg_attach_failed: ' + attach_xml.stderr.decode('utf-8', errors='replace').strip()[-500:])
    plist_data = plistlib.loads(attach_xml.stdout)
    mount_point = None
    device_entry = None
    for entity in plist_data.get('system-entities', []):
        if entity.get('mount-point'):
            mount_point = Path(entity['mount-point'])
            device_entry = entity.get('dev-entry')
            break
    if mount_point is None:
        raise ValueError('dmg_mount_point_not_found')
    try:
        app = mount_point / 'Mimi.app'
        apps_link = mount_point / 'Applications'
        if not app.is_dir() or app.is_symlink():
            raise ValueError('dmg_missing_real_mimi_app')
        if not apps_link.is_symlink() or os.readlink(apps_link) != '/Applications':
            raise ValueError('dmg_missing_applications_symlink')
        source = app / 'Contents/Resources/source'
        required_files = (
            app / 'Contents/MacOS/Mimi',
            app / 'Contents/Info.plist',
            source / 'mac/setup_runtime.sh',
            source / 'backend/deploy/mimi_cli/mimi_harness.py',
            source / 'frontend/server/app.py',
            source / 'requirements-convergence.txt',
        )
        for req in required_files:
            if not req.is_file():
                raise ValueError('dmg_app_missing_required_file: ' + req.relative_to(mount_point).as_posix())
        run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app])
        mounted_app = app_info(app)
        if mounted_app.get('architecture') != ['arm64']:
            raise ValueError('dmg_app_not_arm64')
        mounted_source_sha, mounted_source_entries = digest_tree(source)
        if expected_manifest is not None:
            if mounted_app != expected_manifest.get('app'):
                raise ValueError('dmg_mounted_app_metadata_mismatch')
            if mounted_source_sha != expected_manifest.get('source_tree_sha256') or mounted_source_entries != expected_manifest.get('source_entries'):
                raise ValueError('dmg_mounted_source_digest_mismatch')
        return {
            'dmg_path': str(dmg_path),
            'dmg_sha256': file_sha256(dmg_path),
            'dmg_bytes': dmg_path.stat().st_size,
            'hdiutil_verify': 'PASS',
            'readonly_mount_verify': 'PASS',
            'mounted_codesign_verify': 'PASS',
            'mounted_entries': {
                'Mimi.app': 'directory',
                'Applications': os.readlink(apps_link),
            },
            'setup_script_sha256': file_sha256(source / 'mac/setup_runtime.sh'),
            'source_tree_sha256': mounted_source_sha,
            'source_entries': mounted_source_entries,
            'app': mounted_app,
        }
    finally:
        detach_target = device_entry or str(mount_point)
        p = subprocess.run(['/usr/bin/hdiutil', 'detach', detach_target], capture_output=True, text=True)
        if p.returncode != 0:
            subprocess.run(['/usr/bin/hdiutil', 'detach', detach_target, '-force'], capture_output=True, text=True)


def package_dmg(package, dmg_output, *, volume_name='Mimi', dmgbuild_bin=None, zip_output=None, manifest_output=None):
    package = Path(package).resolve(strict=True)
    manifest = check_package(package)
    if manifest['app'].get('architecture') != ['arm64']:
        raise ValueError('arm64_app_required_for_dmg')
    dmg_output = Path(dmg_output).expanduser().absolute()
    if dmg_output.exists() or dmg_output.is_symlink():
        raise ValueError('dmg_output_already_exists')
    dmg_output.parent.mkdir(parents=True, exist_ok=True)
    app = package / 'Mimi.app'

    design_settings = DMG_DESIGN / 'dmg-settings.py'
    design_bg = DMG_DESIGN / 'background.png'
    design_bg_2x = DMG_DESIGN / 'background@2x.png'
    dmgbuild_cmd = _find_dmgbuild(dmgbuild_bin) if (design_settings.is_file() and design_bg.is_file()) else None
    if dmgbuild_bin and dmgbuild_cmd is None:
        raise ValueError('dmg_design_assets_missing_for_dmgbuild')

    tmp_dmg = dmg_output.with_name('.' + dmg_output.name + '.' + os.urandom(6).hex() + '.tmp.dmg')
    design_hashes = {}
    try:
        if dmgbuild_cmd is not None:
            for item in (design_settings, design_bg, design_bg_2x):
                if item.is_file():
                    design_hashes[item.name] = file_sha256(item)
            run([
                *dmgbuild_cmd,
                '-s', str(design_settings),
                '-D', 'app=' + str(app),
                '-D', 'background=' + str(design_bg),
                volume_name,
                str(tmp_dmg),
            ])
            builder_kind = 'dmgbuild'
        else:
            import tempfile as _tempfile
            with _tempfile.TemporaryDirectory(prefix='.mimi-dmg-stage-', dir=dmg_output.parent) as stage_str:
                stage = Path(stage_str)
                run(['/usr/bin/ditto', app, stage / 'Mimi.app'])
                (stage / 'Applications').symlink_to('/Applications')
                run([
                    '/usr/bin/hdiutil', 'create',
                    '-volname', volume_name,
                    '-srcfolder', str(stage),
                    '-ov',
                    '-format', 'UDZO',
                    str(tmp_dmg),
                ])
            builder_kind = 'hdiutil_fallback'
        os.replace(tmp_dmg, dmg_output)
    finally:
        tmp_dmg.unlink(missing_ok=True)

    verified = verify_dmg(dmg_output, expected_manifest=manifest)
    zip_info = build_zip(package, zip_output) if zip_output else None

    is_adhoc = manifest.get('signing') == 'ad-hoc'
    dmg_manifest = {
        'artifact_kind': 'macos-arm64-dmg',
        'volume_name': volume_name,
        'builder': builder_kind,
        'design_assets_sha256': design_hashes,
        'architecture': 'arm64',
        'signing': manifest.get('signing', 'ad-hoc'),
        'notarized': False,
        'notarization_status': 'NOT_NOTARIZED_LOCAL_CANDIDATE' if is_adhoc else 'NOTARIZATION_NOT_SUBMITTED',
        'runtime_included': False,
        'first_run_initialization': 'Drag Mimi.app to Applications, launch Mimi.app, and click Install and Continue to initialize the isolated Python 3.11-3.13 runtime and SHA-256-verified Hermes kernel online.',
        'kernel_commit': manifest.get('kernel_commit'),
        'package_manifest_kind': manifest.get('kind'),
        'verification': verified,
        'zip_companion': zip_info,
    }
    out_manifest = Path(manifest_output).expanduser().absolute() if manifest_output else dmg_output.with_suffix('.dmg-manifest.json')
    out_manifest.write_text(json.dumps(dmg_manifest, indent=2, ensure_ascii=False) + '\n')
    dmg_manifest['manifest_path'] = str(out_manifest)
    return dmg_manifest


def prepare(source, output, test_home, *, dmg_output=None, zip_output=None, volume_name='Mimi', dmgbuild_bin=None):
    source=Path(source).resolve(strict=True); output=Path(output).absolute()
    for rel in ('backend/deploy/mimi_cli/mimi_harness.py','frontend/server/app.py','requirements-convergence.txt'):
        if not (source/rel).is_file(): raise ValueError('missing_source_component: '+rel)
    if output.exists(): raise ValueError('output_already_exists')
    if source == output or source in output.parents: raise ValueError('output_inside_source')
    if any('.git' in dirs for _,dirs,_ in os.walk(source,followlinks=False)): raise ValueError('git_metadata_in_source')
    pin=kernel_commit(source)
    if not isinstance(pin,str) or not re.fullmatch(r'[0-9a-f]{40}',pin): raise ValueError('kernel_pin_missing_or_invalid')
    original,count=digest_tree(source)
    input_entries, exported, omitted, omitted_paths = source_export_plan(source)
    derivation = _derivation_record(input_entries, omitted, omitted_paths)
    output.mkdir(parents=True)
    args=[str(MAC/'build.sh'),str(output),str(source)]
    if test_home:
        if not Path(test_home).is_absolute(): raise ValueError('test_home_must_be_absolute')
        args.append(test_home)
    env = dict(os.environ, MIMI_BUILD_PYTHON=sys.executable)
    run(args, env=env)
    app=output/'Mimi.app'; packaged,packaged_count=digest_tree(app/'Contents/Resources/source')
    if (original,count)!=digest_tree(source) or digest_entries(exported, True)!=digest_entries(tree_entries(app/'Contents/Resources/source'), True): raise ValueError('source_changed_during_build')
    tools_dir=output/'mac'; tools_dir.mkdir()
    for name in ('Mimi.swift','build.sh','install.py','setup_runtime.sh','release.py','tools.py','tool-help.html','verify_tools.py'):
        shutil.copy2(MAC/name,tools_dir/name)
    cua_mod = _cua_driver_bundle_module(source)
    cua_pin = cua_mod.dependency_inventory() if cua_mod is not None else None
    signing_identity = os.environ.get('MIMI_CODESIGN_IDENTITY', '-')
    manifest={'kind':'paired-source-runtime-setup-required', 'source_review':'caller_must_confirm',
              'source_tree_sha256':packaged,'source_entries':packaged_count,'source_derivation':derivation,'kernel_commit':pin,
              'source_version':'not_supplied_use_tree_sha256','app':app_info(app),
              'signing':'ad-hoc' if signing_identity == '-' else 'developer-id', 'notarized':False,'runtime_included':False,
              'python_requirement':'3.11 through 3.13; separate setup required',
              'host_path':'validated private tool paths plus /usr/bin:/bin:/usr/sbin:/sbin','requirements':(source/'requirements-convergence.txt').read_text(),
              'cua_driver_pin': cua_pin,
              'tools_sha256':{name:hashlib.sha256((tools_dir/name).read_bytes()).hexdigest() for name in ('Mimi.swift','build.sh','install.py','setup_runtime.sh','release.py','tools.py','tool-help.html','verify_tools.py')}}
    (output/'release-manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n')
    check_package(output)
    if dmg_output:
        manifest['dmg'] = package_dmg(output, dmg_output, volume_name=volume_name, dmgbuild_bin=dmgbuild_bin, zip_output=zip_output)
    elif zip_output:
        manifest['zip'] = build_zip(output, zip_output)
    return manifest


def dependency_report(runtime):
    configured=None
    home=None
    if runtime:
        import importlib.util
        spec=importlib.util.spec_from_file_location('mimi_tool_config',MAC/'tools.py'); helper=importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
        home=Path(runtime).expanduser().absolute().parent.parent.parent
        configured=helper.status(helper.private_home(home))
    path=configured['path'] if configured else '/usr/bin:/bin:/usr/sbin:/sbin'
    if home is not None and (home/'runtime/bin').is_dir():
        rt_bin = str(home/'runtime/bin')
        if rt_bin not in path.split(':'):
            path = rt_bin + ':' + path
    env={'HOME':str(Path.home()),'PATH':path,'PYTHONDONTWRITEBYTECODE':'1','CUA_DRIVER_RS_TELEMETRY_ENABLED':'0'}
    result={'finder_path':path,'configured_tools':configured,'tools':{},'runtime':None,'cua_driver':None}
    for name in ('brew','node','npm','npx','cua-driver','limactl','uvx','ffmpeg','ffprobe','pdftotext','pdfinfo'):
        tool_path=shutil.which(name,path=env['PATH'])
        if not tool_path: result['tools'][name]={'available':False}; continue
        flag='-v' if name in ('pdftotext','pdfinfo') else '-version' if name in ('ffmpeg','ffprobe') else '--version'
        p=subprocess.run([tool_path,flag],env=env,capture_output=True,text=True,timeout=15)
        lines=(p.stdout+'\n'+p.stderr).strip().splitlines()
        result['tools'][name]={'available':p.returncode==0,'path':tool_path,'version':lines[0] if lines else None}
    cua_mod = _cua_driver_bundle_module()
    if cua_mod is not None:
        result['cua_driver'] = cua_mod.diagnose_cua_driver(mimi_root=home, env=env, probe_mcp=False, run_driver_doctor=False)
    if runtime:
        py=Path(runtime).expanduser().absolute()
        if not py.is_file() or not os.access(py,os.X_OK): raise ValueError('runtime_python_missing')
        code='import sys,json,importlib.metadata as m; names=["httpx","PyYAML","mcp","aiohttp","openai","pypdf","PyMuPDF","pdfplumber"]; out={}; exec("for name in names:\\n try: out[name]=m.version(name)\\n except m.PackageNotFoundError: out[name]=None"); print(json.dumps({"version":sys.version.split()[0],"packages":out}))'
        report=json.loads(run([py,'-c',code],env=env))
        p=subprocess.run([str(py),'-m','pip','check'],env=env,capture_output=True,text=True,timeout=60)
        report['pip_check_passed']=p.returncode==0; report['pip_check_output']=(p.stdout+p.stderr).strip()
        requirements = py.parent.parent/'hermes-requirements.txt'
        report['kernel_requirements'] = requirements.read_text().splitlines() if requirements.is_file() else None
        result['runtime']=report
    return result


def check_runtime_compatibility(home, manifest):
    py=home/'runtime/bin/python3'
    if not os.access(py,os.X_OK) or not (home/'state/kernel/run_agent.py').is_file() or not (home/'config.json').is_file():
        raise ValueError('runtime_not_installed_use_setup')
    metadata=json.loads((home/'state/mimi-setup.json').read_text())
    if metadata.get('kernel_commit') != manifest.get('kernel_commit'): raise ValueError('kernel_pin_mismatch_preserve_data_and_use_compatible_runtime')
    required={}
    for line in manifest['requirements'].splitlines():
        line=line.strip()
        if not line or line.startswith('#'): continue
        match=re.fullmatch(r'([A-Za-z0-9_.-]+)==([^ ;]+)',line)
        if not match: raise ValueError('unsupported_requirement_format_verify_runtime_manually')
        required[match.group(1)]=match.group(2)
    code = """import sys,json,importlib.metadata as m,tomllib
from pathlib import Path
from packaging.requirements import Requirement
names=json.loads(sys.argv[1]); home=Path(sys.argv[2]); out={}; problems=[]
for name in names:
    try: out[name]=m.version(name)
    except m.PackageNotFoundError: out[name]=None
project=tomllib.loads((home/'state/kernel/pyproject.toml').read_text())['project']
aiohttp=[x for x in project['optional-dependencies']['homeassistant'] if x.startswith('aiohttp==')]
if len(aiohttp)!=1: raise ValueError('kernel_aiohttp_pin_missing')
expected=project['dependencies']+aiohttp
recorded=(home/'runtime/hermes-requirements.txt').read_text().splitlines()
if expected!=recorded: raise ValueError('kernel_requirements_manifest_mismatch')
for line in expected:
    req=Requirement(line)
    if req.marker and not req.marker.evaluate(): continue
    try: installed=m.version(req.name)
    except m.PackageNotFoundError: problems.append(req.name); continue
    if req.specifier and installed not in req.specifier: problems.append(req.name)
print(json.dumps({'version':list(sys.version_info[:2]),'packages':out,'kernel_missing_or_incompatible':problems}))
"""
    env={'HOME':str(Path.home()),'PATH':FINDER_PATH,'PYTHONDONTWRITEBYTECODE':'1'}
    actual=json.loads(run([py,'-c',code,json.dumps(list(required)),home],env=env))
    if not [3,11] <= actual['version'] < [3,14]: raise ValueError('runtime_python_version_incompatible')
    if actual['packages'] != required or actual['kernel_missing_or_incompatible']: raise ValueError('runtime_requirements_mismatch_preserve_data')
    check=subprocess.run([str(py),'-m','pip','check'],env=env,capture_output=True,text=True,timeout=60)
    if check.returncode: raise ValueError('runtime_dependency_check_failed_preserve_data')


def main():
    parser=argparse.ArgumentParser(description=__doc__); sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare'); p.add_argument('--source',required=True); p.add_argument('--output',required=True); p.add_argument('--test-home'); p.add_argument('--dmg',default=None); p.add_argument('--zip',default=None); p.add_argument('--volume-name',default='Mimi'); p.add_argument('--dmgbuild',default=None)
    e=sub.add_parser('export-source'); e.add_argument('--source',required=True); e.add_argument('--output',required=True)
    v=sub.add_parser('verify'); v.add_argument('--package',required=True); v.add_argument('--runtime')
    d=sub.add_parser('package-dmg'); d.add_argument('--package',required=True); d.add_argument('--output',required=True); d.add_argument('--volume-name',default='Mimi'); d.add_argument('--dmgbuild',default=None); d.add_argument('--zip',default=None); d.add_argument('--manifest',default=None)
    vd=sub.add_parser('verify-dmg'); vd.add_argument('--dmg',required=True); vd.add_argument('--package',default=None)
    i=sub.add_parser('install'); i.add_argument('--package',required=True); i.add_argument('--apps',required=True); i.add_argument('--home',default=str(DEFAULT_HOME)); i.add_argument('--setup',action='store_true'); i.add_argument('--python',default='python3'); i.add_argument('--kernel-source',default=''); i.add_argument('--kernel-archive',default=''); i.add_argument('--cua-driver-archive',default='')
    b=sub.add_parser('rollback'); b.add_argument('--previous',required=True); b.add_argument('--apps',required=True); b.add_argument('--home',default=str(DEFAULT_HOME)); b.add_argument('--rollback-cua-driver',action='store_true')
    a=parser.parse_args()
    try:
        if a.command=='prepare': result=prepare(a.source,a.output,a.test_home,dmg_output=a.dmg,zip_output=a.zip,volume_name=a.volume_name,dmgbuild_bin=a.dmgbuild)
        elif a.command=='export-source': result=export_source(a.source,a.output)
        elif a.command=='verify': result={'package':check_package(a.package),'dependencies':dependency_report(a.runtime)}
        elif a.command=='package-dmg': result=package_dmg(a.package,a.output,volume_name=a.volume_name,dmgbuild_bin=a.dmgbuild,zip_output=a.zip,manifest_output=a.manifest)
        elif a.command=='verify-dmg':
            expected = check_package(a.package) if a.package else None
            result = verify_dmg(a.dmg, expected_manifest=expected)
        else:
            sys.path.insert(0,str(MAC)); import install
            if a.command=='install':
                manifest=check_package(a.package); home=Path(a.home).expanduser().absolute(); test_home=manifest['app']['test_home']
                if test_home and Path(test_home).resolve()!=home.resolve(): raise ValueError('package_test_home_mismatch')
                if not test_home and home.resolve()!=DEFAULT_HOME.resolve(): raise ValueError('finder_requires_test_home_bundle_for_isolation')
                apps=Path(a.apps).expanduser().resolve(strict=True)
                if not apps.is_dir(): raise ValueError('apps_directory_required')
                if a.setup:
                    env={'HOME':str(Path.home()),'PATH':FINDER_PATH,'MIMI_HOME':str(home),'PYTHONDONTWRITEBYTECODE':'1'}
                    if a.kernel_archive: env['MIMI_KERNEL_ARCHIVE']=str(Path(a.kernel_archive).resolve(strict=True))
                    if a.cua_driver_archive: env['MIMI_CUA_DRIVER_ARCHIVE']=str(Path(a.cua_driver_archive).resolve(strict=True))
                    run([MAC/'setup_runtime.sh',Path(a.package)/'Mimi.app/Contents/Resources/source',a.kernel_source,a.python],env=env)
                check_runtime_compatibility(home,manifest)
                tool_report=json.loads(run([home/'runtime/bin/python3',Path(a.package)/'Mimi.app/Contents/Resources/tools.py','--home',home,'discover']))
                install.stop_managed_cua_before_swap(home)
                target,previous=install.install(Path(a.package)/'Mimi.app',apps)
            else:
                app=Path(a.previous).resolve(strict=True)
                if not (app/'Contents/Resources/source/backend/deploy/mimi_cli/mimi_harness.py').is_file(): raise ValueError('previous_app_missing_paired_source')
                run(['/usr/bin/codesign','--verify','--deep','--strict',app])
                old_info=app_info(app); rollback_home=Path(a.home).expanduser().absolute(); test_home=old_info['test_home']
                if test_home and Path(test_home).resolve()!=rollback_home.resolve(): raise ValueError('previous_app_test_home_mismatch')
                if not test_home and rollback_home.resolve()!=DEFAULT_HOME.resolve(): raise ValueError('previous_app_uses_default_home')
                old_source=app/'Contents/Resources/source'; pin=kernel_commit(old_source)
                if not pin or not (old_source/'requirements-convergence.txt').is_file(): raise ValueError('previous_source_metadata_missing')
                check_runtime_compatibility(rollback_home,{'kernel_commit':pin,'requirements':(old_source/'requirements-convergence.txt').read_text()})
                install.stop_managed_cua_before_swap(rollback_home)
                cua_rollback=None
                if a.rollback_cua_driver:
                    cua_mod = _cua_driver_bundle_module(old_source)
                    if cua_mod is None: raise ValueError('cua_driver_bundle_module_missing')
                    cua_rollback = cua_mod.rollback_bundle(rollback_home/'runtime')
                target,previous=install.install(app,a.apps)
            result={'installed':str(target),'previous_retained':str(previous) if previous else None}
            if a.command=='install': result['tool_status']=tool_report
            elif cua_rollback is not None: result['cua_driver_rollback']=cua_rollback
        print(json.dumps(result,indent=2,ensure_ascii=False)); return 0
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        print('Mimi release: '+str(e),file=sys.stderr); return 1

if __name__=='__main__': sys.exit(main())
