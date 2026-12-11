from collections import Counter

from .eligibility import active_thread, authorized, key, number, resolve


def evaluate(query, records, policy, context):
    day = number(query.get('day'),'出行序日')
    name = key(query['thread'],'咨询') if 'thread' in query else None
    thread = active_thread(records, name, context['actor'], day, policy)
    fields = resolve(query, thread, policy)
    unresolved = [slot for slot in ('zone','craft','minute') if slot not in fields]
    if unresolved:
        return {'items':[], 'missing':unresolved, 'context':fields}
    group = fields.get('group','public')
    has_authority = authorized(records,fields['zone'],group,context['actor'],day)
    result, excluded = [], Counter()
    visible_versions = {}
    for row in records:
        if row.get('kind') != 'permit' or row['zone'] != fields['zone']:
            continue
        if row['role'] != 'public' and (row['role'] != group or not has_authority):
            continue
        visible_versions[row['id']] = row['revision']
        if not row['days'][0] <= day < row['days'][1]:
            excluded['公告不在有效日'] += 1
        elif fields['craft'] > row['craft']:
            excluded['船数超限'] += 1
        elif not any(start <= fields['minute'] < end for start,end in row['hours']):
            excluded['时段不准入'] += 1
        else:
            result.append({'id':row['id'],'title':row['title'],'desk':row['desk'],'priority':row['priority'],
                           'citation':{'clause':row['clause'],'revision':row['revision'],'authority':row['role']}})
    expired = sorted(name for name, revision in (thread['evidence'].items() if thread else ())
                     if name in visible_versions and visible_versions[name] != revision)
    result.sort(key=lambda row:(-row['priority'],row['id']))
    return {'items':result,'context':fields,'excluded':dict(excluded),'stale_citations':expired,'missing':[]}
