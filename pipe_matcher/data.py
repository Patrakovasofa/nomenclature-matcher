import hashlib
import json
from pathlib import Path
from .parsing import normalize, parse, split_replacements

def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

def load(path): return json.loads(Path(path).read_text(encoding='utf-8'))

def prepare(source, directory, seed=42):
    rows = load(source)
    groups = {}
    exceptions = []
    for row in rows:
        key = normalize(row['request'])
        group = groups.setdefault(key, {'id': hashlib.sha256(key.encode()).hexdigest(), 'text': row['request'], 'years': [], 'targets': [], 'provenance': []})
        group['years'].append(row['year'])
        group['targets'].extend(split_replacements(row['replacement']))
        group['provenance'].append({k: row[k] for k in ['year', 'sheet', 'row']})
        q = parse(row['request'])
        for candidate in split_replacements(row['replacement']):
            c = parse(candidate)
            reason = 'request_parse' if not q.valid else 'candidate_parse' if not c.valid else 'size_mismatch' if q.size != c.size else 'family_mismatch' if q.family != c.family else ''
            if reason: exceptions.append({'request_id': group['id'], 'request': row['request'], 'candidate': candidate, 'reason': reason, 'year': row['year'], 'sheet': row['sheet'], 'row': row['row']})
    for g in groups.values():
        g['years'] = sorted(set(g['years'])); g['targets'] = sorted(set(g['targets']))
    ordered = sorted(groups.values(), key=lambda g: g['id'])
    train = [g for g in ordered if 2022 in g['years']]
    new = [g for g in ordered if 2022 not in g['years']]
    val, test = [], []
    for family in ['НГП', 'ОБС', 'НКТ', '']:
        items = [g for g in new if parse(g['text']).family == family]
        items.sort(key=lambda g: hashlib.sha256(f'{seed}:{g["id"]}'.encode()).hexdigest())
        ntrain = len(items)//4 if family == 'НГП' else 0
        train.extend(items[:ntrain])
        remaining = items[ntrain:]
        val.extend(remaining[::2]); test.extend(remaining[1::2])
    splits = {'train': train, 'validation': val, 'test': test}
    folder = Path(directory)
    manifest = {'seed': seed, 'source_sha256': hashlib.sha256(Path(source).read_bytes()).hexdigest(), 'split_ids': {k: [g['id'] for g in v] for k,v in splits.items()}, 'counts': {k: len(v) for k,v in splits.items()}, 'note': '2023 was already inspected in E5 diagnostics; this is a development split, not an untouched acceptance set.'}
    if (folder/'manifest.json').exists() and load(folder/'manifest.json') != manifest:
        raise ValueError('Разбиение уже сохранено с другими данными или параметрами. Используйте новую папку для новой версии.')
    for name, values in splits.items(): save(folder/f'{name}.json', values)
    save(folder/'manifest.json', manifest)
    save(folder/'exceptions.json', exceptions)
    return splits, manifest
