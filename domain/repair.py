"""补编版：按班次容量修复索引欠件。

A hand-off edition is compared with the append/withdraw records up to the
hand-off watermark.  A report is owed when the terms the change log says it
should carry differ from the terms actually posted in the edition.  A
supplement edition applies at most one shift's worth of repairs and leaves the
remaining reports owed for the next shift.

A report that was withdrawn before it ever entered the edition has neither
posted nor expected terms, so it never consumes capacity.
"""
from hashlib import sha256
from itertools import combinations
from math import comb

from domain.generation import tokenize
from domain.inputs import fail, integer, one, rows, text

DEFAULT_CAPACITY = 3
MAX_ENUMERATED = 200_000
POOL = 64


def base_through(conn, generation):
    """First change sequence already folded into ``generation``."""
    supplement = conn.execute(
        'SELECT base FROM supplements WHERE generation=?', (generation,)
    ).fetchone()
    if supplement is not None:
        return supplement['base']
    return one(conn, 'SELECT through FROM generations WHERE generation=?', (generation,))['through']


def _candidates(conn, generation, base, through):
    """Owed reports among the change records in ``(base, through]``.

    The change log is the authority: the latest record at or before ``through``
    decides what the report should carry.  A later withdrawal that has not yet
    been recorded does not retroactively change a historical hand-off view.
    ``remarks`` is immutable once a report is recorded, so an ``upsert`` record
    always describes the terms it posted at that revision.
    """
    records = rows(
        conn,
        """
        WITH latest AS (
            SELECT report, action, revision,
                   ROW_NUMBER() OVER (PARTITION BY report ORDER BY sequence DESC) AS position
            FROM changes
            WHERE sequence > ? AND sequence <= ?
        )
        SELECT l.report, l.action, l.revision AS event_revision, r.remarks,
               (SELECT group_concat(p.term, char(31))
                  FROM postings p
                 WHERE p.generation=? AND p.report=l.report) AS terms
          FROM latest l
          JOIN reports r ON r.report=l.report
         WHERE l.position=1
           AND (l.action='upsert'
                OR EXISTS (SELECT 1 FROM postings p
                            WHERE p.generation=? AND p.report=l.report))
         ORDER BY l.report
        """,
        (base, through, generation, generation),
    )
    result = []
    for record in records:
        posted = set(record['terms'].split(chr(31))) if record['terms'] else set()
        if record['action'] == 'upsert':
            desired = set(tokenize(record['remarks']))
        else:
            desired = set()
        obsolete = posted - desired
        added = desired - posted
        if not obsolete and not added:
            continue
        if added and not obsolete:
            kind = 'post'
        elif obsolete and not added:
            kind = 'remove'
        else:
            kind = 'mixed'
        result.append({
            'report': record['report'],
            'kind': kind,
            'obsolete_terms': len(obsolete),
            'added_terms': len(added),
            'revision': record['event_revision'],
            'desired': sorted(desired),
            'terms': [{'term': term, 'action': 'remove'} for term in sorted(obsolete)]
                     + [{'term': term, 'action': 'add'} for term in sorted(added)],
        })
    return result


def _select(candidates, capacity):
    """Pick the reports repaired in one shift.

    Both sides of the work (obsolete terms to clear, new terms to post) must
    be represented whenever both exist and capacity allows.  Among feasible
    choices, clearing more obsolete terms wins; ties are broken by more newly
    posted terms, then by the lexicographically smallest report ids.
    """
    if not candidates:
        return []
    has_remove = any(c['obsolete_terms'] for c in candidates)
    has_post = any(c['added_terms'] for c in candidates)
    both = has_remove and has_post and capacity >= 2
    size = min(capacity, len(candidates))
    ordered = sorted(candidates, key=lambda c: c['report'])
    count = len(ordered)

    def total(choice):
        return (sum(ordered[i]['obsolete_terms'] for i in choice),
                sum(ordered[i]['added_terms'] for i in choice))

    def covers(choice):
        if not both:
            return True
        selected = [ordered[i] for i in choice]
        return (any(c['obsolete_terms'] for c in selected)
                and any(c['added_terms'] for c in selected))

    if comb(count, size) <= MAX_ENUMERATED:
        best = None
        for choice in combinations(range(count), size):
            if not covers(choice):
                continue
            value = total(choice)
            if best is None or value > best[0]:
                best = (value, choice)
        return [ordered[i] for i in best[1]] if best else []

    return _greedy(ordered, size, both, has_remove, has_post)


def _greedy(ordered, size, both, has_remove, has_post):
    """Deterministic fallback for very large owed sets.

    Start from the strongest candidates on each side, then apply any strict
    Pareto-improving swap until none remains, so a dominated choice is never
    returned.
    """
    def by_obsolete(item):
        return (-item['obsolete_terms'], -item['added_terms'], item['report'])

    def by_added(item):
        return (-item['added_terms'], -item['obsolete_terms'], item['report'])

    pool = {}
    for key in (by_obsolete, by_added):
        for item in sorted(ordered, key=key)[:POOL]:
            pool[item['report']] = item
    pool = sorted(pool.values(), key=lambda c: c['report'])

    def total(items):
        return (sum(i['obsolete_terms'] for i in items), sum(i['added_terms'] for i in items))

    def covers(items):
        if not both:
            return True
        return (any(i['obsolete_terms'] for i in items)
                and any(i['added_terms'] for i in items))

    chosen = sorted(pool, key=by_obsolete)[:size]
    if both and not covers(chosen):
        chosen = []
        if has_remove:
            chosen.append(sorted((c for c in pool if c['obsolete_terms']), key=by_obsolete)[0])
        if has_post:
            candidate = sorted((c for c in pool if c['added_terms']), key=by_added)[0]
            if candidate not in chosen:
                chosen.append(candidate)
        for item in sorted(pool, key=by_obsolete):
            if len(chosen) >= size:
                break
            if item not in chosen:
                chosen.append(item)
        chosen = chosen[:size]

    improved = size <= 8
    rounds = 0
    while improved and rounds < size * len(pool):
        improved = False
        rounds += 1
        current = total(chosen)
        best = None
        for index, dropped in enumerate(chosen):
            for candidate in pool:
                if candidate in chosen:
                    continue
                trial = chosen[:index] + chosen[index + 1:] + [candidate]
                if len({c['report'] for c in trial}) != len(trial) or not covers(trial):
                    continue
                value = total(trial)
                if value > current and (best is None or value > best[0]):
                    best = (value, sorted(trial, key=lambda c: c['report']))
        if best is not None:
            chosen = best[1]
            improved = True
    return sorted(chosen, key=lambda c: c['report'])[:size]


def _store_terms(conn, generation, candidates):
    for item in candidates:
        for entry in item['terms']:
            conn.execute(
                'INSERT INTO repair_terms (generation, report, term, action) VALUES (?, ?, ?, ?)',
                (generation, item['report'], entry['term'], entry['action']),
            )


def _store_postings(conn, generation, parent, selected):
    conn.execute(
        'INSERT INTO postings SELECT ?,term,report,revision FROM postings WHERE generation=?',
        (generation, parent),
    )
    for item in selected:
        conn.execute('DELETE FROM postings WHERE generation=? AND report=?', (generation, item['report']))
        for term in item['desired']:
            conn.execute(
                'INSERT INTO postings VALUES (?,?,?,?)',
                (generation, term, item['report'], item['revision']),
            )
    count = conn.execute(
        'SELECT count(DISTINCT report) FROM postings WHERE generation=?', (generation,)
    ).fetchone()[0]
    listing = rows(
        conn,
        'SELECT term,report,revision FROM postings WHERE generation=? ORDER BY term,report',
        (generation,),
    )
    conn.execute(
        'UPDATE generations SET document_count=?,digest=? WHERE generation=?',
        (count, sha256(repr(listing).encode()).hexdigest(), generation),
    )


def _brief(item):
    return {
        'report': item['report'],
        'kind': item['kind'],
        'obsolete_terms': item['obsolete_terms'],
        'added_terms': item['added_terms'],
        'revision': item['revision'],
    }


def _detail(conn, generation, repair):
    return {
        **repair,
        'terms': rows(
            conn,
            'SELECT term,action FROM repair_terms WHERE generation=? AND report=? '
            'ORDER BY action,term',
            (generation, repair['report']),
        ),
    }


def owed_reports(conn, generation, through):
    """Reports whose terms still need repair as of ``through``.

    For a plain edition the whole window since its cursor is compared against
    its postings.  For a supplement edition the answer is the work recorded at
    build time plus any report touched afterwards, recomputed from the newer
    records; asking for a cursor before the build replays the parent edition.
    """
    supplement = conn.execute(
        'SELECT parent, base, through AS built_through FROM supplements WHERE generation=?',
        (generation,),
    ).fetchone()
    if supplement is None:
        return _candidates(conn, generation, base_through(conn, generation), through)
    if through < supplement['built_through']:
        return _candidates(conn, supplement['parent'],
                           base_through(conn, supplement['parent']), through)
    touched = _candidates(conn, generation, supplement['built_through'], through)
    changed = {
        row['report'] for row in rows(
            conn,
            'SELECT DISTINCT report FROM changes WHERE sequence > ? AND sequence <= ?',
            (supplement['built_through'], through),
        )
    }
    stored = rows(
        conn,
        'SELECT report,kind,obsolete_terms,added_terms,revision FROM repairs '
        'WHERE generation=? AND selected=0 ORDER BY report',
        (generation,),
    )
    owed = [record for record in stored if record['report'] not in changed]
    owed.extend(touched)
    owed.sort(key=lambda item: item['report'])
    return owed


def _summary(conn, generation, through=None):
    record = one(
        conn,
        'SELECT s.generation,s.parent,s.base,s.through AS built_through,s.capacity,'
        'g.document_count FROM supplements s JOIN generations g USING(generation) '
        'WHERE s.generation=?',
        (generation,),
    )
    tip = conn.execute('SELECT coalesce(max(sequence),0) FROM changes').fetchone()[0]
    cursor = record['built_through'] if through is None else through
    repairs = rows(
        conn,
        'SELECT report,kind,obsolete_terms,added_terms,revision,selected,rank FROM repairs '
        'WHERE generation=? ORDER BY rank',
        (generation,),
    )
    selected = [_detail(conn, generation, r) for r in repairs if r['selected']]
    remaining = [_detail(conn, generation, r) for r in repairs if not r['selected']]
    owed = []
    if record['base'] <= cursor <= tip:
        # A withdrawal recorded after the build stops the report being owed;
        # recompute only the records newer than the build.
        owed = owed_reports(conn, generation, cursor)
    return {
        'generation': record['generation'],
        'parent': record['parent'],
        'base': record['base'],
        'built_through': record['built_through'],
        'through': cursor,
        'tip': tip,
        'capacity': record['capacity'],
        'document_count': record['document_count'],
        'repaired_count': len(selected),
        'repaired': selected,
        'repaired_obsolete_terms': sum(r['obsolete_terms'] for r in repairs if r['selected']),
        'repaired_added_terms': sum(r['added_terms'] for r in repairs if r['selected']),
        'remaining_count': len(remaining),
        'remaining': remaining,
        'owed_count': len(owed),
        'owed': [item['report'] for item in owed],
        'owed_reports': [_brief(item) for item in owed],
    }


def build_supplement(conn, body, role):
    generation = text(body, 'generation')
    parent = text(body, 'parent')
    through = integer(body, 'through')
    capacity = integer(body, 'capacity', 1, 1000) if 'capacity' in body else DEFAULT_CAPACITY

    previous = conn.execute('SELECT * FROM supplements WHERE generation=?', (generation,)).fetchone()
    if previous is not None:
        if (previous['parent'], previous['through'], previous['capacity']) != (parent, through, capacity):
            fail('Supplement generation was already built with a different plan', code='generation_exists')
        return _summary(conn, generation, through)
    if conn.execute('SELECT 1 FROM generations WHERE generation=?', (generation,)).fetchone():
        fail('Generation was already built with a different plan', code='generation_exists')

    source = one(conn, 'SELECT * FROM generations WHERE generation=?', (parent,))
    if source['state'] != 'ready':
        fail('Cannot branch an unretained parent', code='retired_parent')
    base = base_through(conn, parent)
    tip = conn.execute('SELECT coalesce(max(sequence),0) FROM changes').fetchone()[0]
    if not source['through'] <= through <= tip or not base <= through:
        fail('Generation cursor is beyond the available index events', code='index_watermark')

    candidates = _candidates(conn, parent, base, through)
    selected = _select(candidates, capacity)
    chosen = {item['report'] for item in selected}
    ranked = sorted(
        candidates,
        key=lambda c: (c['report'] not in chosen, -c['obsolete_terms'], -c['added_terms'], c['report']),
    )

    conn.execute(
        'INSERT INTO generations (generation, parent, through) VALUES (?, ?, ?)',
        (generation, parent, through),
    )
    conn.execute(
        'INSERT INTO supplements (generation, parent, base, through, capacity) VALUES (?, ?, ?, ?, ?)',
        (generation, parent, base, through, capacity),
    )
    for position, item in enumerate(ranked, 1):
        conn.execute(
            'INSERT INTO repairs (generation, report, kind, obsolete_terms, added_terms, revision, selected, rank) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (generation, item['report'], item['kind'], item['obsolete_terms'], item['added_terms'],
             item['revision'], 1 if item['report'] in chosen else 0, position),
        )
    _store_terms(conn, generation, candidates)
    _store_postings(conn, generation, parent, selected)
    return _summary(conn, generation, through)


def supplement_record(conn, body, role):
    generation = text(body, 'generation')
    return {**_summary(conn, generation), 'found': True}


def report_repair_list(conn, body, role):
    generation = text(body, 'generation')
    one(conn, 'SELECT 1 FROM supplements WHERE generation=?', (generation,))
    report = text(body, 'report') if 'report' in body else None
    query = (
        'SELECT report,kind,obsolete_terms,added_terms,revision,selected,rank FROM repairs '
        'WHERE generation=?'
    )
    params = [generation]
    if report is not None:
        query += ' AND report=?'
        params.append(report)
    query += ' ORDER BY rank'
    data = rows(conn, query, params)
    for item in data:
        item['terms'] = rows(
            conn,
            'SELECT term,action FROM repair_terms WHERE generation=? AND report=? ORDER BY action,term',
            (generation, item['report']),
        )
    return {'records': data, 'count': len(data), 'truncated': False}


def repair_backlog(conn, body, role):
    requested = body.get('generation')
    if requested is None:
        latest = conn.execute(
            "SELECT generation FROM generations WHERE state='ready' "
            "ORDER BY through DESC, generation DESC LIMIT 1"
        ).fetchone()
        generation = latest['generation'] if latest else None
    else:
        generation = text(body, 'generation')
        one(conn, 'SELECT 1 FROM generations WHERE generation=?', (generation,))
    tip = conn.execute('SELECT coalesce(max(sequence),0) FROM changes').fetchone()[0]
    through = integer(body, 'through') if 'through' in body else tip

    if generation is None:
        return {
            'tip': tip, 'generation': None, 'through': through,
            'pending': 0, 'owed_count': 0, 'owed': [], 'owed_reports': [],
            'pending_changes': max(tip - through, 0), 'events': [],
        }
    base = base_through(conn, generation)
    if not base <= through <= tip:
        fail('Backlog cursor is beyond the available index events', code='index_watermark')

    # A withdrawal recorded after the build stops the report being owed; the
    # stored remainder plus only the newer records is enough to answer.
    owed = owed_reports(conn, generation, through)

    events = rows(
        conn,
        'SELECT change,sequence FROM changes WHERE sequence>? ORDER BY sequence LIMIT 100',
        (through,),
    ) if tip > through else []
    return {
        'tip': tip,
        'generation': generation,
        'base': base,
        'through': through,
        'pending': len(owed),
        'owed_count': len(owed),
        'owed': [item['report'] for item in owed],
        'owed_reports': [_brief(item) for item in owed],
        'pending_changes': max(tip - through, 0),
        'events': events,
    }
