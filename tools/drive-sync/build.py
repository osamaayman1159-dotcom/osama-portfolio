#!/usr/bin/env python3
"""Turn a Drive change plan into ready-to-publish site files.

Runs in the workspace box (needs Pillow). Reads the plan detect.py wrote plus the
current index.html/en.html, converts the new images to the site's webp sizes,
updates the P data array and the project grid, and writes a handoff folder.

  python3 build.py --plan /downloads/drive-sync/plan.json \
      --site-dir /downloads/drive-sync/site --out /downloads/drive-sync/out
"""
import argparse, json, os, re, shutil, sys
from PIL import Image, ImageOps

AR, EN = 'ar', 'en'
CAT_EN = {'brands': 'Brands', 'dr': 'Clinics', 'gym': 'Gym', 'store': 'Stores',
          'furniture': 'Furniture & Home', 'cafe': 'Cafés & restaurants', 'travel': 'Travel',
          'others': 'Misc', 'events': 'Events', 'actors': 'Actors'}
CAT_AR = {'brands': 'براندات', 'dr': 'عيادات', 'gym': 'جيم', 'store': 'متاجر',
          'furniture': 'أثاث وأدوات منزلية', 'cafe': 'مطاعم وكافيهات', 'travel': 'سفر',
          'others': 'منوّع', 'events': 'مناسبات', 'actors': 'ممثلين'}


def slugify(name):
    s = name.strip().lower()
    s = s.replace('&', ' and ')
    s = re.sub(r'[^\w\u0600-\u06FF]+', '-', s)
    s = re.sub(r'-{2,}', '-', s).strip('-')
    return s


def display_name(folder_name):
    """Drive folder names are lowercase; the site shows Title Case with short words uppercased."""
    if any(c.isupper() for c in folder_name):
        return folder_name.strip()
    out = []
    for w in folder_name.split():
        # short all-consonant words are acronyms (nsg -> NSG, sms -> SMS); 'tag' stays 'Tag'
        acronym = len(w) <= 3 and not any(v in w.lower() for v in 'aeiouy')
        out.append(w.upper() if acronym else w[:1].upper() + w[1:])
    return ' '.join(out)


def get_p(html):
    m = re.search(r'const P=(\[.*?\]);\n', html, re.S)
    if not m:
        raise SystemExit('P array not found')
    return json.loads(m.group(1)), m.span(1)


def put_p(html, data):
    """Rewrite the P array in place. Re-finds it because card edits shift the offsets."""
    m = re.search(r'const P=(\[.*?\]);\n', html, re.S)
    if not m:
        raise SystemExit('P array not found while writing')
    body = ','.join(json.dumps(p, ensure_ascii=False) for p in data)
    return html[:m.start(1)] + '[' + body + ']' + html[m.end(1):]


def convert(src, out_full, out_thumb, full_w=1200, thumb_w=400):
    im = Image.open(src)
    im = ImageOps.exif_transpose(im)
    if im.mode in ('RGBA', 'LA', 'P'):
        bg = Image.new('RGB', im.size, (255, 255, 255))
        im = im.convert('RGBA')
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert('RGB')
    made = {}
    for path, w, q in ((out_full, full_w, 82), (out_thumb, thumb_w, 80)):
        img = im
        if im.width > w:
            h = max(1, round(im.height * w / im.width))
            img = im.resize((w, h), Image.LANCZOS)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        img.save(path, 'WEBP', quality=q, method=6)
        made[path] = (img.size, os.path.getsize(path))
    return made


CARD_RE = re.compile(r'<article class="proj rv".*?</article>', re.S)


def new_card(template, lang, slug, name, cat, thumbs, num, grad_base):
    block = template
    block = re.sub(r'data-cat="[^"]*"', f'data-cat="{cat}"', block, count=1)
    block = re.sub(r'data-open="[^"]*"', f'data-open="{slug}"', block, count=1)
    label = ('افتح ' if lang == AR else 'Open ') + name
    block = re.sub(r'aria-label="[^"]*"', f'aria-label="{label}"', block, count=1)
    block = re.sub(r'g([bsfel])\d+', lambda m: f'g{m.group(1)}{grad_base}', block)
    # thumbnails
    # the site fills all three thumbnail slots, repeating the first images when a project has fewer
    slots = [thumbs[i % len(thumbs)] for i in range(3)] if thumbs else []
    thumbs_html = ''.join(
        f'<img src="assets/t/{t}" alt="{name}" loading=lazy decoding="async" class="">' for t in slots)
    block = re.sub(r'<span class="th" aria-hidden="true">.*?</span>',
                   f'<span class="th" aria-hidden="true">{thumbs_html}</span>', block, flags=re.S)
    block = re.sub(r'<span class="n">\d+</span>', f'<span class="n">{num:02d}</span>', block, count=1)
    catlabel = CAT_AR[cat] if lang == AR else CAT_EN[cat]
    block = re.sub(r'<span class="nm">.*?</span>\s*<span class="sw-arrow"',
                   f'<span class="nm">{name}<small>{catlabel}</small></span><span class="sw-arrow"',
                   block, flags=re.S)
    return block


def renumber(html, lang):
    """Renumber every card caption in grid order so the visible numbers stay sequential."""
    cards = list(CARD_RE.finditer(html))
    for i, m in enumerate(reversed(cards), start=1):
        pass
    out, last = [], 0
    for i, m in enumerate(cards, start=1):
        out.append(html[last:m.start()])
        out.append(re.sub(r'<span class="n">\d+</span>', f'<span class="n">{i:02d}</span>', m.group(0), count=1))
        last = m.end()
    out.append(html[last:])
    return ''.join(out)


def update_lead(html, count, lang):
    if lang == AR:
        return re.sub(r'\d+( مشروع في)', f'{count}\\1', html, count=1)
    return re.sub(r'\d+( projects across)', f'{count}\\1', html, count=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', required=True)
    ap.add_argument('--site-dir', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--apply-removals', action='store_true', help='also delete projects whose Drive folder is gone')
    a = ap.parse_args()

    plan = json.load(open(a.plan, encoding='utf-8'))
    pages = {}
    for lang, fname in ((AR, 'index.html'), (EN, 'en.html')):
        html = open(os.path.join(a.site_dir, fname), encoding='utf-8').read()
        P, span = get_p(html)
        pages[lang] = {'html': html, 'P': P, 'span': span, 'file': fname}

    assets = os.path.join(a.out, 'assets')
    os.makedirs(os.path.join(assets, 't'), exist_ok=True)
    report = {'new_projects': [], 'images_added': [], 'renamed': [], 'needs_description': [],
              'not_handled': [], 'removed': plan.get('removed_projects', []),
              'videos': [], 'errors': []}

    max_grad = 0
    for lang in pages:
        for m in re.finditer(r'g[bsfel](\d+)', pages[lang]['html']):
            max_grad = max(max_grad, int(m.group(1)))

    # ---- new projects -------------------------------------------------
    for proj in plan.get('new_projects', []):
        if not proj.get('on_site'):
            report['not_handled'].append(
                {'name': proj['name'], 'why': proj.get('note') or 'no matching site category'})
            continue
        cat = proj['category']
        name = display_name(proj['name'])
        slug = f'{cat}--{slugify(proj["name"])}'
        if any(p['s'] == slug for p in pages[AR]['P']):
            report['errors'].append({'name': proj['name'], 'why': f'slug {slug} already exists'})
            continue
        max_grad += 1
        grad = max_grad
        thumbs = []
        for idx, img in enumerate(proj['images'], start=1):
            base = f'{slug}-{idx}'
            made = convert(img['download_path'], os.path.join(assets, base + '.webp'),
                           os.path.join(assets, 't', base + '.webp'))
            report['images_added'].append({'project': name, 'file': img['name'], 'asset': f'assets/{base}.webp',
                                           'full': made[os.path.join(assets, base + ".webp")][0],
                                           'kb_full': round(made[os.path.join(assets, base + ".webp")][1] / 1024),
                                           'kb_thumb': round(made[os.path.join(assets, "t", base + ".webp")][1] / 1024)})
            thumbs.append(base + '.webp')
        entry_ar = {'s': slug, 'ar': name, 'en': name, 'cat': CAT_AR[cat], 'imgs': [f'assets/{t}' for t in thumbs],
                    'drive': proj['name'], 'd': f'«{name}» — صور من شغلنا معاهم في {CAT_AR[cat]}. الوصف لسه محتاج كتابة.'}
        entry_en = dict(entry_ar, cat=CAT_EN[cat],
                        d=f'"{name}" — images from our work with them in {CAT_EN[cat]}. Description still to be written.')
        for lang, entry in ((AR, entry_ar), (EN, entry_en)):
            pages[lang]['P'].append(entry)
            tmpl = CARD_RE.search(pages[lang]['html']).group(0)
            card = new_card(tmpl, lang, slug, name, cat, thumbs, len(pages[lang]['P']), grad)
            last = list(CARD_RE.finditer(pages[lang]['html']))[-1]
            pages[lang]['html'] = pages[lang]['html'][:last.end()] + '\n' + card + pages[lang]['html'][last.end():]
        report['new_projects'].append({'name': name, 'slug': slug, 'cat': cat,
                                       'images': len(thumbs), 'skipped_images': proj.get('skipped_images', 0)})
        report['needs_description'].append({'name': name, 'slug': slug})
        if proj.get('videos'):
            report['videos'].append({'project': name, 'files': proj['videos'], 'note': 'videos are not copied automatically'})
        plan['manifest_next']['projects'][proj['folder_id']]['site_slug'] = slug

    # ---- new / changed images on existing projects ---------------------
    for proj in plan.get('changed_projects', []):
        slug = proj['site_slug']
        for lang in pages:
            entry = next((p for p in pages[lang]['P'] if p['s'] == slug), None)
            if entry is None:
                report['errors'].append({'name': proj['name'], 'why': f'{slug} missing from {pages[lang]["file"]}'})
                continue
            if proj.get('renamed'):
                new_name = display_name(proj['renamed']['to'])
                entry['ar'] = entry['en'] = new_name
                entry['drive'] = proj['renamed']['to']
                pages[lang]['html'] = pages[lang]['html'].replace(
                    f'data-open="{slug}"', f'data-open="{slug}"')
                report['renamed'].append({'slug': slug, 'from': proj['renamed']['from'], 'to': proj['renamed']['to']})
        for img in proj.get('new_images', []):
            entry_ar = next((p for p in pages[AR]['P'] if p['s'] == slug), None)
            if entry_ar is None:
                continue
            idx = 1 + max([int(m.group(1)) for m in
                           (re.match(r'assets/.*?-(\d+)\.webp$', u) for u in entry_ar['imgs']) if m] or [0])
            base = f'{slug}-{idx}'
            made = convert(img['download_path'], os.path.join(assets, base + '.webp'),
                           os.path.join(assets, 't', base + '.webp'))
            for lang in pages:
                entry = next((p for p in pages[lang]['P'] if p['s'] == slug), None)
                if entry is not None:
                    entry['imgs'].append(f'assets/{base}.webp')
            report['images_added'].append({'project': slug, 'file': img['name'], 'asset': f'assets/{base}.webp',
                                           'full': made[os.path.join(assets, base + '.webp')][0],
                                           'kb_full': round(made[os.path.join(assets, base + ".webp")][1] / 1024),
                                           'kb_thumb': round(made[os.path.join(assets, "t", base + ".webp")][1] / 1024)})
        if proj.get('changed_images'):
            report['not_handled'].append({'name': proj['name'], 'why': f'{len(proj["changed_images"])} existing image(s) changed in Drive; a changed file keeps its site asset, so this needs a decision'})
        if proj.get('new_videos'):
            report['videos'].append({'project': proj['name'], 'files': [v['name'] for v in proj['new_videos']],
                                     'note': 'videos are not copied automatically'})

    # ---- removals ------------------------------------------------------
    if a.apply_removals:
        for gone in plan.get('removed_projects', []):
            if not gone.get('site_slug'):
                continue
            for lang in pages:
                pages[lang]['P'] = [p for p in pages[lang]['P'] if p['s'] != gone['site_slug']]
                pages[lang]['html'] = re.sub(
                    r'<article class="proj rv"[^>]*data-open="%s".*?</article>\n?' % re.escape(gone['site_slug']),
                    '', pages[lang]['html'], flags=re.S)

    # ---- write ---------------------------------------------------------
    for lang in pages:
        html = put_p(pages[lang]['html'], pages[lang]['P'])
        html = renumber(html, lang)
        html = update_lead(html, len(pages[lang]['P']), lang)
        open(os.path.join(a.out, pages[lang]['file']), 'w', encoding='utf-8').write(html)

    os.makedirs(os.path.join(a.out, 'data'), exist_ok=True)
    json.dump(plan['manifest_next'], open(os.path.join(a.out, 'data', 'drive-manifest.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    json.dump(report, open(os.path.join(a.out, 'report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    # ---- self checks ---------------------------------------------------
    checks = {}
    for lang in pages:
        path = os.path.join(a.out, pages[lang]['file'])
        html = open(path, encoding='utf-8').read()
        P, _ = get_p(html)
        cards = CARD_RE.findall(html)
        ids = re.findall(r'id="(g[bsfel]\d+)"', html)
        checks[lang] = {
            'p_entries': len(P), 'cards': len(cards), 'match': len(P) == len(cards),
            'duplicate_gradient_ids': len(ids) != len(set(ids)),
            'missing_new_assets': [r['asset'] for r in report['images_added']
                                   if not os.path.exists(os.path.join(a.out, r['asset']))],
            'caption_numbers_ok': [m.group(1) for m in re.finditer(r'<span class="n">(\d+)</span>', html)]
                                   == [f'{i:02d}' for i in range(1, len(cards) + 1)],
        }
    report['checks'] = checks
    json.dump(report, open(os.path.join(a.out, 'report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps({'new_projects': len(report['new_projects']), 'images_added': len(report['images_added']),
                      'checks': checks, 'needs_description': len(report['needs_description'])},
                     ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
