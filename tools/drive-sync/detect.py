#!/usr/bin/env python3
"""Detect changes in the Drive portfolio folder against the last synced baseline.

Runs in the tools box (needs the `tools` CLI). Writes a change plan JSON and
downloads the new/changed images so build.py can turn them into site assets.

  python3 detect.py --config config.json --baseline            # (re)write the baseline manifest
  python3 detect.py --config config.json --manifest data/drive-manifest.json
"""
import argparse, datetime, json, os, re, subprocess, sys, unicodedata

IMG_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.gif', '.bmp'}
VID_EXT = {'.mp4', '.mov', '.m4v', '.webm'}
TOOLS = os.environ.get('TOOLS_BIN', 'tools')


def log(*a):
    print(*a, file=sys.stderr)


def run(*args):
    p = subprocess.run([TOOLS, *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"tools {' '.join(args)} failed: {(p.stderr or p.stdout).strip()[:500]}")
    return json.loads(p.stdout or '{}')


def ext(name):
    return os.path.splitext(name)[1].lower()


def kind(name):
    e = ext(name)
    if e in IMG_EXT:
        return 'image'
    if e in VID_EXT:
        return 'video'
    return 'other'


def list_folder(fid, limit=100):
    out = run('google-drive', 'list-folder', '--folder-id', fid, '--limit', str(limit), '--json')
    files = out.get('files', []) or []
    if len(files) >= limit:
        log(f"WARNING: folder {fid} hit the {limit}-file listing limit; some files may be missing")
    return files


def is_folder(f):
    return f.get('mime_type') == 'application/vnd.google-apps.folder'


def fetch_site_projects(cfg):
    """Read the live site's P array so Drive folders can be joined to site slugs."""
    out = run('github', 'get-file-content', '--owner', cfg['site']['repo_owner'],
              '--repo', cfg['site']['repo'], '--path', 'index.html', '--json')
    html = out.get('content', '')
    m = re.search(r'const P=(\[.*?\]);\n', html, re.S)
    if not m:
        raise RuntimeError('could not find the P array in index.html')
    return json.loads(m.group(1))


def build_state(cfg):
    root = cfg['root_folder_id']
    cats = {c['folder_id']: c for c in cfg['categories']}
    ignored = {c['folder_id']: c for c in cfg['ignored_categories']}
    state = {'root_folder_id': root, 'projects': {}, 'files': {}, 'loose_root_files': [],
             'unmapped_categories': [], 'ignored_categories': {}}

    top = list_folder(root, cfg['limits']['list_limit'])
    for f in top:
        if not is_folder(f):
            state['loose_root_files'].append({'id': f['id'], 'name': f['name'],
                                              'size': f.get('size'), 'mtime': f.get('modified_time')})
            continue
        if f['id'] in ignored:
            state['ignored_categories'][f['id']] = {'name': ignored[f['id']]['folder'],
                                                    'reason': ignored[f['id']]['reason'],
                                                    'projects': {}}
        elif f['id'] not in cats:
            state['unmapped_categories'].append({'id': f['id'], 'name': f['name']})

    for cid, cat in cats.items():
        for proj in list_folder(cid, cfg['limits']['list_limit']):
            if not is_folder(proj):
                state['files'][proj['id']] = {'name': proj['name'], 'mtime': proj.get('modified_time'),
                                              'size': proj.get('size'), 'project_id': cid,
                                              'kind': kind(proj['name'])}
                continue
            p = {'id': proj['id'], 'name': proj['name'], 'mtime': proj.get('modified_time'),
                 'category_id': cid, 'category': cat['cat'], 'files': []}
            for f in list_folder(proj['id'], cfg['limits']['list_limit']):
                if is_folder(f):
                    state['unmapped_categories'].append({'id': f['id'], 'name': f"{proj['name']}/{f['name']}"})
                    continue
                p['files'].append(f['id'])
                state['files'][f['id']] = {'name': f['name'], 'mtime': f.get('modified_time'),
                                           'size': f.get('size'), 'project_id': proj['id'],
                                           'kind': kind(f['name'])}
            state['projects'][proj['id']] = p

    for iid, ic in ignored.items():
        for proj in list_folder(iid, cfg['limits']['list_limit']):
            if is_folder(proj):
                ids = []
                for f in list_folder(proj['id'], cfg['limits']['list_limit']):
                    if is_folder(f):
                        continue
                    ids.append(f['id'])
                    state['files'][f['id']] = {'name': f['name'], 'mtime': f.get('modified_time'),
                                               'size': f.get('size'), 'project_id': proj['id'],
                                               'kind': kind(f['name'])}
                state['ignored_categories'][iid]['projects'][proj['id']] = {'name': proj['name'], 'files': ids}
    return state


def join_site(state, site_projects, cfg):
    """Map each Drive project folder to a site slug (or None when it is not on the site)."""
    aliases = {k.strip().lower(): v.strip().lower() for k, v in cfg.get('drive_aliases', {}).items()}
    by_name = {}
    for p in site_projects:
        by_name.setdefault((p.get('drive') or '').strip().lower(), []).append(p)
    overrides = cfg.get('project_overrides', {})
    out = {}
    for pid, proj in state['projects'].items():
        name = proj['name'].strip().lower()
        target = aliases.get(name, name)
        cands = by_name.get(target, [])
        ov = overrides.get(proj['name'].strip().lower()) or overrides.get(proj['name'].strip())
        cat = ov['cat'] if ov else proj['category']
        match = None
        for c in cands:
            if c['s'].split('--')[0] in (cat, 'video'):
                match = c
                break
        if match is None and len(cands) == 1:
            match = cands[0]
        out[pid] = match['s'] if match else None
        proj['site_slug'] = out[pid]
        if ov:
            proj['category'] = ov['cat']
    return out


def make_manifest(state, cfg):
    return {
        'version': 1,
        'synced_at': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
        'root_folder_id': state['root_folder_id'],
        'root_folder_name': cfg.get('root_folder_name'),
        'projects': {pid: {'name': p['name'], 'category': p['category'],
                           'site_slug': p.get('site_slug'), 'mtime': p['mtime'],
                           'file_count': len(p['files'])} for pid, p in state['projects'].items()},
        'files': state['files'],
        'ignored_categories': {k: {'name': v['name'], 'projects': v['projects']}
                               for k, v in state['ignored_categories'].items()},
    }


def diff(state, manifest, cfg):
    mfiles = manifest.get('files', {})
    mprojects = manifest.get('projects', {})
    new_projects, changed, removed, ignored_changes = [], [], [], []
    cap = cfg['limits']['max_images_per_project']

    for pid, proj in state['projects'].items():
        known = mprojects.get(pid)
        imgs = [f for f in proj['files'] if state['files'][f]['kind'] == 'image']
        vids = [f for f in proj['files'] if state['files'][f]['kind'] == 'video']
        if known is None:
            if proj.get('site_slug') is None:
                preview = sorted(imgs, key=lambda f: state['files'][f]['name'].lower())[:3]
                new_projects.append({'folder_id': pid, 'name': proj['name'], 'category': proj['category'],
                                     'site_slug': None, 'on_site': False,
                                     'images': [{'id': f, **{k: state['files'][f][k] for k in ('name', 'size', 'mtime')}} for f in preview],
                                     'videos': [state['files'][v]['name'] for v in vids],
                                     'note': 'new folder, but it has no matching category/section on the site'})
                continue
            picked = sorted(imgs, key=lambda f: state['files'][f]['name'].lower())[:cap]
            new_projects.append({'folder_id': pid, 'name': proj['name'], 'category': proj['category'],
                                 'site_slug': None, 'on_site': True,
                                 'images': [{'id': f, **{k: state['files'][f][k] for k in ('name', 'size', 'mtime')}} for f in picked],
                                 'skipped_images': max(0, len(imgs) - len(picked)),
                                 'videos': [state['files'][v]['name'] for v in vids]})
            continue
        if proj.get('site_slug') is None:
            newfiles = [f for f in proj['files'] if f not in mfiles]
            if newfiles:
                ignored_changes.append({'folder': proj['name'], 'new_files': len(newfiles),
                                        'note': 'folder is not on the site, changes ignored'})
            continue
        new_imgs = [f for f in imgs if f not in mfiles]
        chg_imgs = [f for f in imgs if f in mfiles and
                    (mfiles[f]['mtime'] != state['files'][f]['mtime'] or mfiles[f]['size'] != state['files'][f]['size'])]
        new_vids = [f for f in vids if f not in mfiles]
        removed_files = [{'id': f, 'name': mfiles[f]['name']} for f in mfiles
                         if mfiles[f].get('project_id') == pid and f not in proj['files']]
        renamed = None
        if known['name'].strip().lower() != proj['name'].strip().lower():
            renamed = {'from': known['name'], 'to': proj['name']}
        entry = {'folder_id': pid, 'name': proj['name'], 'site_slug': proj['site_slug'],
                 'category': proj['category'], 'renamed': renamed,
                 'new_images': [{'id': f, **{k: state['files'][f][k] for k in ('name', 'size', 'mtime')}}
                                for f in sorted(new_imgs, key=lambda f: state['files'][f]['name'].lower())[:cap]],
                 'changed_images': [{'id': f, **{k: state['files'][f][k] for k in ('name', 'size', 'mtime')}}
                                    for f in chg_imgs[:cap]],
                 'new_videos': [{'id': f, **{k: state['files'][f][k] for k in ('name', 'size', 'mtime')}} for f in new_vids],
                 'removed_files': removed_files,
                 'skipped_images': max(0, len(new_imgs) - cap)}
        if entry['new_images'] or entry['changed_images'] or entry['new_videos'] or renamed or removed_files:
            changed.append(entry)

    for pid, proj in mprojects.items():
        if pid not in state['projects']:
            removed.append({'folder_id': pid, 'name': proj['name'], 'site_slug': proj.get('site_slug')})

    return {'new_projects': new_projects, 'changed_projects': changed, 'removed_projects': removed,
            'ignored_changes': ignored_changes}


def download(entries, cfg):
    """Download image files for every project in the plan. Returns path per file id."""
    paths, collisions = {}, []
    for p in entries:
        for f in p.get('images', []) + p.get('new_images', []) + p.get('changed_images', []):
            out = run('google-drive', 'download', '--file-id', f['id'], '--json')
            path = out.get('file_path')
            f['download_path'] = path
            if path in paths.values():
                collisions.append({'id': f['id'], 'name': f['name'], 'path': path})
            paths[f['id']] = path
    return paths, collisions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json'))
    ap.add_argument('--manifest', help='current baseline manifest (JSON file)')
    ap.add_argument('--baseline', action='store_true', help='write a fresh baseline manifest instead of a plan')
    ap.add_argument('--no-download', action='store_true')
    ap.add_argument('--out', help='where to write the plan (default: config paths.plan_file)')
    a = ap.parse_args()

    cfg = json.load(open(a.config, encoding='utf-8'))
    site_projects = fetch_site_projects(cfg)
    state = build_state(cfg)
    join_site(state, site_projects, cfg)

    if a.baseline:
        man = make_manifest(state, cfg)
        man['site_projects'] = len(site_projects)
        out = a.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'drive-manifest.json')
        json.dump(man, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(json.dumps({'baseline': out, 'projects': len(man['projects']), 'files': len(man['files']),
                          'on_site': sum(1 for p in man['projects'].values() if p['site_slug']),
                          'not_on_site': sum(1 for p in man['projects'].values() if not p['site_slug'])},
                         ensure_ascii=False, indent=1))
        return

    manifest = {'files': {}, 'projects': {}}
    if a.manifest and os.path.exists(a.manifest):
        manifest = json.load(open(a.manifest, encoding='utf-8'))
    plan = diff(state, manifest, cfg)
    if not a.no_download:
        _, collisions = download(plan['new_projects'] + plan['changed_projects'], cfg)
        plan['download_collisions'] = collisions
    plan['generated_at'] = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    plan['root_folder_id'] = state['root_folder_id']
    plan['unmapped_categories'] = state['unmapped_categories']
    plan['loose_root_files'] = state['loose_root_files']
    plan['manifest_next'] = make_manifest(state, cfg)
    plan['has_changes'] = bool(plan['new_projects'] or plan['changed_projects'] or plan['removed_projects'])
    out = a.out or cfg['paths']['plan_file']
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(plan, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps({'plan': out, 'has_changes': plan['has_changes'],
                      'new_projects': len(plan['new_projects']),
                      'changed_projects': len(plan['changed_projects']),
                      'removed_projects': len(plan['removed_projects']),
                      'collisions': len(plan.get('download_collisions') or [])}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
