"""Backup-first explicit-root deployment. Never stops a process or removes a tree."""
import json
from pathlib import Path
import shutil
import subprocess
import uuid
import importlib.util
import ntpath
import time
import re
from copy import deepcopy

from safe_files import bounded, digest, safe_root, write_json

STATE = 'app/install-state.json'
MANAGED_APP = {'app/atlas_launcher.py','app/companion/Atlas Companion.exe','app/companion/NOTICE.md','app/bar/Atlas.exe','app/bar/coucou-hook.exe','app/bar/NOTICE.md'}
SHELL = {'main.cjs','policy.cjs','package.json','atlas.ico','island.cjs','island.html','island-preload.cjs','island-config.json','island-logo.png'}
DASHBOARD_MODULES = {'core-settings.mjs','models.mjs','skills.mjs','bot-computer.mjs','studio.html'}


class StartupRecoveryError(OSError):
    """Keep installed payloads when a shortcut recovery needs manual repair."""


def allowed_target(target):
    target = target.replace('\\','/')
    if target in {'app/startup-tools/'+name for name in ('install_engine.py','safe_files.py','windows_links.py','startup_links.ps1','startup_manifest.py')}:return True
    if target in MANAGED_APP or target in {'README.md','integrations/coucou/README.md','integrations/coucou/coucou_bridge.py','atlas-dashboard/index.html'}: return True
    parts = target.split('/')
    if any(x.lower() in {'auth.json','credentials.json','secrets.json','settings.json','chat-memory.json'} or x.lower().startswith('.env') for x in parts):return False
    if len(parts)==2 and parts[0]=='atlas-dashboard' and parts[1] in DASHBOARD_MODULES:return True
    if len(parts)==3 and parts[:2]==['skills','definitions']:
        return parts[2]=='README.md' or re.fullmatch(r'[a-z][a-z0-9-]{0,99}\.json',parts[2]) is not None
    if len(parts)==2 and parts[0]=='atlas-core' and parts[1].endswith('.py') and not parts[1].startswith('test_'): return True
    if target.startswith('atlas/agents/') and Path(target).suffix in {'.json','.md'} and not any(x in {'data','logs','sessions'} for x in parts): return True
    return any(target==folder+'/'+name for folder in ('atlas-dashboard/desktop-app','atlas-dashboard/app/resources/app') for name in SHELL)


def load_package(root, package):
    root, package = safe_root(root), safe_root(package)
    manifest = json.loads(bounded(package,'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schema_version') != 1: raise ValueError('Unsupported package manifest')
    seen = set()
    for row in manifest['files']:
        target = row['target']
        if not allowed_target(target) or target.lower() in seen: raise ValueError(f'Private or unsupported deployment target: {target}')
        seen.add(target.lower()); bounded(root,target)
        source = bounded(package,row['source'])
        if not source.is_file() or digest(source) != row['sha256']: raise ValueError(f'Package hash mismatch: {target}')
    return manifest


def preview(root, profile, package, *, python, pythonw, webview):
    root,profile = safe_root(root),safe_root(profile)
    manifest = load_package(root,package)
    missing = []
    for label,value in [('Python',python),('windowless Python',pythonw),('WebView2',webview)]:
        if not Path(value).is_file(): missing.append(f'{label}: {value}')
    for rel in manifest['dependencies']['files']:
        if not bounded(root,rel).is_file(): missing.append(f'existing runtime: {rel}')
    modules = manifest['dependencies'].get('python_modules',[])
    if Path(python).is_file() and modules:
        check = subprocess.run([str(python),'-c','import importlib.util,json,sys; names=json.loads(sys.argv[1]); print(json.dumps([x for x in names if importlib.util.find_spec(x) is None]))',json.dumps(modules)],capture_output=True,text=True)
        if check.returncode: missing.append('Python module probe failed: '+check.stderr.strip())
        else: missing.extend('Python module: '+x for x in json.loads(check.stdout))
    if missing: raise ValueError('Missing dependencies; no changes made:\n'+'\n'.join(missing))
    return {'status':'preview','root':str(root),'profile':str(profile),'targets':[x['target'] for x in manifest['files']],
            'activation':'Source updates require a safe later core restart; current tasks are retained.'}


def _state(root):
    return json.loads(bounded(root,STATE).read_text(encoding='utf-8'))


def install(root, profile, package, *, python, pythonw, webview, after_write=None):
    root,profile,package = safe_root(root),safe_root(profile),safe_root(package)
    preview(root,profile,package,python=python,pythonw=pythonw,webview=webview)
    if bounded(root,STATE).exists() and _state(root)['status']!='uninstalled': raise ValueError('Atlas is already managed; use Repair-Atlas')
    return _apply(root,profile,package,pythonw,after_write)


def _apply(root,profile,package,pythonw,after_write=None,baseline=None):
    manifest = load_package(root,package)
    backup_rel = 'backups/desktop-'+uuid.uuid4().hex
    backup_dir = bounded(root,backup_rel); backup_dir.mkdir(parents=True)
    rows=[]
    for index,item in enumerate(manifest['files']):
        # The live catalog is mutable user data. Bootstrap only an absent
        # catalog; neither repair nor uninstall owns an existing registry.
        if item['target'] == 'atlas/agents/registry.json' and any(
            bounded(root, rel).exists() for rel in ('agents/registry.json','atlas/agents/registry.json')
        ):
            continue
        target=bounded(root,item['target']); saved=bounded(root,backup_rel+f'/{index:03d}.backup')
        row={**item,'backup':None,'original_sha256':None}
        if target.exists():
            if not target.is_file(): raise ValueError(f'Destination is not a file: {target}')
            row['original_sha256']=digest(target); shutil.copy2(target,saved)
            if digest(saved)!=row['original_sha256']: raise ValueError('Backup hash mismatch')
            row['backup']=str(saved)
        rows.append(row)
    restore=bounded(root,backup_rel+'/restore-manifest.json')
    record={'schema_version':1,'root':str(root),'profile':str(profile),'status':'prepared','files':rows}
    write_json(restore,record)
    # No deployment writes yet. Abort without overwriting a concurrent edit.
    for row in rows:
        path=bounded(root,row['target'])
        if (digest(path) if path.exists() else None)!=row['original_sha256']: raise ValueError('Target changed during backup')
    written=[]
    try:
        for row in rows:
            path=bounded(root,row['target']); path.parent.mkdir(parents=True,exist_ok=True)
            # copy2 may truncate its destination before raising. Every attempted
            # output belongs to recovery, including the failing copy itself.
            written.append(row);shutil.copy2(bounded(package,row['source']),path)
            if digest(path)!=row['sha256']: raise ValueError('Installed file hash mismatch')
            if after_write: after_write(path)
        record['status']='installed';write_json(restore,record)
        state={'schema_version':1,'root':str(root),'profile':str(profile),'status':'installed','restore_manifest':str(restore),
               'baseline_manifest':baseline or str(restore),'files':rows,'pythonw':str(pythonw),
               'bar_sha256':manifest.get('bar_sha256'),'companion_sha256':manifest.get('companion_sha256'),'startup':None,'activation':'Restart/activation pending; no running core was stopped.'}
        state['installed_at']=time.time()
        write_json(bounded(root,STATE),state);return state
    except Exception:
        for row in reversed(written):
            path=bounded(root,row['target'])
            if row['backup']: shutil.copy2(row['backup'],path)
            elif path.exists(): path.unlink()
        record['status']='rolled-back';write_json(restore,record);raise


def repair(root,profile,package,*,python,pythonw,webview):
    root,profile,package=safe_root(root),safe_root(profile),safe_root(package)
    old=_state(root)
    if old['status']!='installed':raise ValueError('Use install for an uninstalled package')
    if old['profile']!=str(profile): raise ValueError('Selected profile differs from installation')
    preview(root,profile,package,python=python,pythonw=pythonw,webview=webview)
    state=_apply(root,profile,package,pythonw,baseline=old['baseline_manifest'])
    # A refresh may begin managing additional existing files. Preserve their
    # first pre-package bytes alongside the original installation baseline.
    baseline_path=bounded(root,Path(old['baseline_manifest']).relative_to(root).as_posix())
    baseline=json.loads(baseline_path.read_text(encoding='utf-8'))
    known={x['target'] for x in baseline['files']}
    baseline['files'].extend(row for row in state['files'] if row['target'] not in known)
    write_json(baseline_path,baseline)
    current={row['target']:row for row in old['files']}
    current.update({row['target']:row for row in state['files']})
    state['files']=list(current.values())
    state['startup']=old['startup'];write_json(bounded(root,STATE),state);return state


def uninstall(root,profile):
    root,profile=safe_root(root),safe_root(profile);state=_state(root)
    if state['profile']!=str(profile): raise ValueError('Selected profile differs from installation')
    if state['status']=='uninstalled':return state
    baseline_path=bounded(root,Path(state['baseline_manifest']).relative_to(root).as_posix())
    baseline=json.loads(baseline_path.read_text(encoding='utf-8'))
    originals={row['target']:row for row in baseline['files']}
    preserved=[]
    # Verify every saved file before any restoration.
    for row in originals.values():
        if row['backup']:
            saved=bounded(root,Path(row['backup']).relative_to(root).as_posix())
            if digest(saved)!=row['original_sha256']: raise ValueError('Recovery backup hash mismatch')
    preserved.extend(_restore_startup(root,profile,state))
    for row in state['files']:
        target=bounded(root,row['target'])
        if target.exists() and digest(target)!=row['sha256']:
            preserved.append(row['target']);continue
        original=originals.get(row['target'])
        if original and original['backup']: shutil.copy2(original['backup'],target)
        elif target.exists(): target.unlink()
    result={**state,'status':'uninstalled','preserved':preserved}
    write_json(bounded(root,STATE),result);return result


def _classifier():
    local=Path(__file__).with_name('startup_manifest.py')
    source=local if local.exists() else Path(__file__).resolve().parents[2]/'work/desktop-startup-repair/startup_manifest.py'
    spec=importlib.util.spec_from_file_location('atlas_startup_classifier',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def _definitions(root,profile,state):
    launcher=bounded(root,'app/atlas_launcher.py')
    common=f'"{launcher}" --root "{root}"'
    return [('profile','Atlas.lnk',str(state['pythonw']),common+' --startup'),
            ('root','Atlas.lnk',str(state['pythonw']),common+' --open')]


def _link_path(root,profile,row):
    return bounded(profile if row['scope']=='profile' else root,row['target'])


def _legacy_dashboard_script(root, profile, pythonw):
    """Return the exact old full-dashboard login script when it targets Atlas.

    Startup inventory is deliberately narrow: a filename alone is not enough,
    and arbitrary VBS files are never classified as Atlas-owned entries.
    """
    path = bounded(profile, 'Atlas Dashboard.vbs')
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding='utf-8-sig').replace('\r\n', '\n').lower()
    except (OSError, UnicodeError):
        return None
    root_text = str(Path(root)).replace('/', '\\').rstrip('\\').lower()
    python_text = str(Path(pythonw)).replace('/', '\\').lower()
    required = (
        "currentdirectory = \"" + root_text + "\\atlas-dashboard\"",
        'shell.run',
        python_text + '"" ""',
        root_text + '\\atlas-dashboard\\open_at_login.py',
        ', 0, false',
    )
    if not all(fragment in text for fragment in required):
        return None
    return {'path': str(path), 'target': path.name, 'scope': 'profile',
            'legacy_kind': 'dashboard-vbs', 'original_sha256': digest(path)}


def configure_startup(root,profile,links,*,enabled=True):
    root,profile=safe_root(root),safe_root(profile);state=_state(root)
    if state['profile']!=str(profile): raise ValueError('Selected profile differs from installation')
    if state['status']!='installed':raise ValueError('Startup changes require an installed package')
    original_state=deepcopy(state)
    definitions=_definitions(root,profile,state)
    entries=links.inventory();preflight={}
    for scope,name,target,args in definitions:
        path=bounded(profile if scope=='profile' else root,name)
        before=digest(path) if path.exists() else None
        if path.exists():
            entry=links.read(path)
            if not entry or ntpath.normcase(entry['target'])!=ntpath.normcase(target) or entry['arguments']!=args:
                raise ValueError(f'Refusing unrelated named shortcut: {path}')
        if (digest(path) if path.exists() else None)!=before:raise ValueError('Shortcut changed during inspection')
        preflight[(scope,name)]=before
    previous=deepcopy(state.get('startup'))
    if previous is not None:
        migration_rel='backups/startup-name-migration-'+uuid.uuid4().hex
        retained=[]
        for row in previous['files']:
            if row['target']=='Atlas Desktop.lnk' and not row.get('candidate'):
                path=_link_path(root,profile,row)
                if not path.exists():continue
                if digest(path)!=row['installed_sha256']:raise ValueError('Old managed shortcut changed; preserved')
                saved=bounded(root,migration_rel+'/'+row['scope']+'.backup');saved.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(path,saved)
                if digest(saved)!=digest(path):raise ValueError('Old shortcut backup hash mismatch')
                row.update(candidate=True,backup=str(saved),original_sha256=digest(path))
            retained.append(row)
        previous['files']=retained
        for scope,name,_,_ in definitions:
            if not any(x['scope']==scope and x['target']==name for x in previous['files']):
                previous['files'].append({'scope':scope,'target':name,'installed_sha256':None,'backup':None,'original_sha256':None})
    if previous is None:
        classifier=_classifier(); candidates=classifier.find_console_entries(entries,str(root))
        bridge=str(root/'integrations/coucou/coucou_bridge.py')
        for entry in entries:
            tokens=classifier._tokens(entry.get('arguments',''))
            if ntpath.basename(entry.get('target','')).lower()=='pythonw.exe' and len(tokens)==2 and ntpath.normcase(ntpath.normpath(tokens[0]))==ntpath.normcase(ntpath.normpath(bridge)) and tokens[1]=='--launch':
                candidates.append(entry)
        for entry in entries:
            if Path(entry['path']).name=='Atlas Desktop.lnk' and ntpath.normcase(entry.get('target',''))==ntpath.normcase(str(state['pythonw'])) and entry.get('arguments','')=='\"'+str(root/'app/atlas_launcher.py')+'\" --root \"'+str(root)+'\" --startup':
                candidates.append(entry)
        dashboard = _legacy_dashboard_script(root, profile, state['pythonw'])
        if dashboard is not None:
            candidates.append(dashboard)
        backup_rel='backups/startup-'+uuid.uuid4().hex
        bounded(root,backup_rel).mkdir(parents=True)
        rows=[{'scope':scope,'target':name,'installed_sha256':None} for scope,name,_,_ in definitions]
        managed={str(_link_path(root,profile,row)) for row in rows}
        rows.extend({'scope':'profile','target':Path(x['path']).name,'installed_sha256':None,'candidate':True,
                     'legacy_kind':x.get('legacy_kind')} for x in candidates if str(Path(x['path'])) not in managed)
        for i,row in enumerate(rows):
            path=_link_path(root,profile,row);row['backup']=None;row['original_sha256']=None
            if path.exists():
                saved=bounded(root,backup_rel+f'/{i:03d}.backup');row['original_sha256']=digest(path);shutil.copy2(path,saved)
                if digest(saved)!=row['original_sha256']:raise ValueError('Shortcut backup hash mismatch')
                row['backup']=str(saved)
        previous={'files':rows,'retired':[],'enabled':False,'manifest':str(bounded(root,backup_rel+'/restore-manifest.json'))}
        write_json(previous['manifest'],previous)
        for row in rows:
            path=_link_path(root,profile,row)
            if (digest(path) if path.exists() else None)!=row['original_sha256']:raise ValueError('Shortcut changed during backup')
    return _commit_shortcuts(root,profile,state,original_state,previous,links,definitions,preflight,enabled)


def _commit_shortcuts(root,profile,state,original_state,previous,links,definitions,preflight,enabled):
    original_previous=deepcopy(previous);updated=deepcopy(previous)
    operation_rel='backups/startup-operation-'+uuid.uuid4().hex
    bounded(root,operation_rel).mkdir(parents=True)
    operation_manifest=bounded(root,operation_rel+'/restore-manifest.json')
    operations=[];attempted=[];temporary=[]
    record={'status':'prepared','files':operations}
    try:
        for index,(scope,name,target,args) in enumerate(definitions):
            row=next(x for x in updated['files'] if x['scope']==scope and x['target']==name)
            path=_link_path(root,profile,row);original_hash=digest(path) if path.exists() else None
            if original_hash!=preflight[(scope,name)]:raise ValueError('Shortcut changed before transaction; preserved')
            operation={'scope':scope,'target':name,'original_sha256':original_hash,'backup':None,'staged':None,'sha256':None}
            operations.append(operation)
            if original_hash is not None:
                backup=bounded(root,operation_rel+f'/{index:03d}.backup');shutil.copy2(path,backup)
                if digest(backup)!=original_hash:raise ValueError('Shortcut transaction backup hash mismatch')
                operation['backup']=str(backup)
            if scope=='profile' and not enabled:
                if original_hash is not None and original_hash!=row['installed_sha256']:
                    raise ValueError('Startup link changed; preserved')
            else:
                # The adapter may save successfully and then fail. Stage outside
                # Startup so no executable login link is exposed before commit.
                staged=bounded(root,operation_rel+f'/{index:03d}-staged.lnk')
                links.create(staged,target,args,root)
                operation['staged']=str(staged);operation['sha256']=digest(staged)
                row['installed_sha256']=operation['sha256']
                # Atlas may be on D: while Startup is on C:. Only the final
                # replacement is atomic: copy verified bytes into an exclusive
                # non-.lnk sibling on the destination volume first.
                local={'scope':scope,'target':'atlas-shortcut-'+uuid.uuid4().hex+'.tmp'}
                local_path=_link_path(root,profile,local)
                with local_path.open('xb') as output:
                    temporary.append(local)
                    with staged.open('rb') as source:shutil.copyfileobj(source,output)
                if digest(local_path)!=operation['sha256']:raise ValueError('Shortcut staging copy hash mismatch')
                operation['local_staged']=local
        write_json(operation_manifest,record)
        for operation in operations:
            path=_link_path(root,profile,operation)
            if (digest(path) if path.exists() else None)!=operation['original_sha256']:
                raise ValueError('Shortcut changed before commit; preserved')
            attempted.append(operation)
            if operation['staged']:
                staged=_link_path(root,profile,operation['local_staged'])
                if digest(staged)!=operation['sha256']:raise ValueError('Staged shortcut changed')
                staged.replace(path)
            elif path.exists():path.unlink()
        updated['enabled']=enabled;state['startup']=updated
        write_json(updated['manifest'],updated);write_json(bounded(root,STATE),state)
        record['status']='committed';write_json(operation_manifest,record)
        return state
    except Exception as failure:
        recovery_errors=[]
        for operation in reversed(attempted):
            try:
                path=_link_path(root,profile,operation);current=digest(path) if path.exists() else None
                if current==operation['original_sha256']:continue
                if current!=operation['sha256']:raise ValueError('Concurrent shortcut change preserved')
                if operation['backup']:
                    backup=bounded(root,Path(operation['backup']).relative_to(root).as_posix())
                    if digest(backup)!=operation['original_sha256']:raise ValueError('Shortcut recovery hash mismatch')
                    shutil.copy2(backup,path)
                elif path.exists():path.unlink()
            except Exception as error:recovery_errors.append(str(error))
        for path,value in [(previous['manifest'],original_previous),(bounded(root,STATE),original_state)]:
            try:write_json(path,value)
            except Exception as error:recovery_errors.append(str(error))
        record['status']='recovery-required' if recovery_errors else 'rolled-back'
        try:write_json(operation_manifest,record)
        except Exception as error:recovery_errors.append(str(error))
        if recovery_errors:
            raise StartupRecoveryError(f'Shortcut recovery requires repair; keep installed launcher. Manifest: {operation_manifest}. '+ '; '.join(recovery_errors)) from failure
        raise
    finally:
        # These paths were exclusively created by this operation. There are no
        # temporary executable .lnk files in Startup, even after adapter failure.
        for local in temporary:
            try:
                path=_link_path(root,profile,local)
                if path.exists():path.unlink()
            except Exception as error:
                raise StartupRecoveryError(f'Shortcut temporary-file recovery requires repair; keep installed launcher. Manifest: {operation_manifest}') from error


def retire_duplicates(root,profile,links,*,process_id):
    root,profile=safe_root(root),safe_root(profile);state=_state(root)
    if state['profile']!=str(profile):raise ValueError('Selected profile differs from installation')
    if state['status']!='installed':raise ValueError('Startup verification requires an installed package')
    expected=bounded(root,'app/bar/Atlas.exe' if state.get('bar_sha256') else 'app/companion/Atlas Companion.exe');observation=links.observe(process_id)
    if not observation.get('visible') or observation.get('pid')!=process_id or observation.get('started_at',0)<state['installed_at'] or Path(observation.get('path','')).resolve()!=expected or digest(expected)!=(state.get('bar_sha256') or state['companion_sha256']):
        raise ValueError('Current installed companion path, package hash, and visible window must be verified before retiring duplicates')
    startup=state.get('startup')
    if startup is None:raise ValueError('Configure startup before verified retirement')
    candidates=[x for x in startup['files'] if x.get('candidate') and x['target'] not in startup['retired']]
    for row in candidates:
        path=_link_path(root,profile,row)
        if digest(path)!=row['original_sha256']:raise ValueError('Reviewed startup entry changed; preserved')
        saved=bounded(root,Path(row['backup']).relative_to(root).as_posix())
        if digest(saved)!=row['original_sha256']:raise ValueError('Startup recovery hash mismatch')
    for row in candidates:
        _link_path(root,profile,row).unlink();startup['retired'].append(row['target'])
        write_json(startup['manifest'],startup);write_json(bounded(root,STATE),state)
    return state


def _restore_startup(root,profile,state):
    startup=state.get('startup');preserved=[]
    if not startup:return preserved
    for row in startup['files']:
        if row['backup']:
            saved=bounded(root,Path(row['backup']).relative_to(root).as_posix())
            if digest(saved)!=row['original_sha256']:raise ValueError('Startup recovery hash mismatch')
    for row in startup['files']:
        if row.get('candidate') and row['target'] not in startup['retired']:continue
        path=_link_path(root,profile,row)
        if path.exists() and (row.get('candidate') or digest(path)!=row['installed_sha256']):
            preserved.append(str(path));continue
        if row['backup']:shutil.copy2(row['backup'],path)
        elif path.exists():path.unlink()
    return preserved
