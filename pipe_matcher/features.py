from .parsing import parse, normalize

CATEGORICAL = ['family', 'query_strength', 'candidate_strength', 'query_group', 'candidate_group', 'query_method', 'candidate_method', 'query_connection', 'candidate_connection']
NUMERIC = ['diameter', 'wall', 'same_strength', 'same_group', 'same_method', 'same_connection', 'standards_overlap', 'requirements_overlap', 'token_jaccard', 'char_jaccard', 'query_missing', 'candidate_missing']
NAMES = CATEGORICAL + NUMERIC

def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b)/len(a | b) if a | b else 0.0

def features(query, candidate):
    q, c = parse(query), parse(candidate)
    qs, cs = normalize(query), normalize(candidate)
    cats = [q.family, q.strength, c.strength, q.group, c.group, q.manufacturing, c.manufacturing, q.connection, c.connection]
    values = [float(q.diameter or 0), float(q.wall or 0), int(bool(q.strength) and q.strength == c.strength), int(bool(q.group) and q.group == c.group), int(bool(q.manufacturing) and q.manufacturing == c.manufacturing), int(bool(q.connection) and q.connection == c.connection), jaccard(q.standards, c.standards), jaccard(q.requirements, c.requirements), jaccard(qs.split(), cs.split()), jaccard([qs[i:i+3] for i in range(len(qs)-2)], [cs[i:i+3] for i in range(len(cs)-2)]), sum(not v for v in [q.strength, q.group, q.manufacturing, q.connection]), sum(not v for v in [c.strength, c.group, c.manufacturing, c.connection])]
    return [v or '__UNKNOWN__' for v in cats] + values
