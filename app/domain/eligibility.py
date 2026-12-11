import re
import unicodedata


KEY = re.compile(r'[^\W_][\w-]{0,49}\Z', re.ASCII)


def key(value, field):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError(f'{field}编号无效')
    return value


def number(value, field, low=0, high=1_000_000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{field}须在 {low} 至 {high} 之间')
    return value


def text(value):
    if not isinstance(value, str) or len(value) > 100:
        raise ValueError('咨询应是至多 100 字的文本')
    return unicodedata.normalize('NFKC', value).strip().casefold()


def active_thread(records, name, actor, day, policy):
    row = next((row for row in records if row['id'] == name and row.get('kind') == 'thread' and row['owner'] == actor), None)
    return row if row and 0 <= day - row['last_day'] <= policy['max_age'] else None


def resolve(query, thread, policy):
    fields = dict(thread['slots']) if thread else {}
    term = text(query.get('text', ''))
    if 'zone' in query:
        source = text(query['zone'])
        zone = policy['places'].get(source)
        if zone is None:
            raise ValueError('落水点未登记')
        fields['zone'] = zone
    else:
        places = {location for word, location in policy['places'].items() if word in term}
        if len(places) > 1:
            fields.pop('zone', None)
        elif places:
            fields['zone'] = places.pop()
    if 'group' in query:
        fields['group'] = key(query['group'],'出行组')
    if 'craft' in query:
        fields['craft'] = number(query['craft'],'独木舟数',1,policy['group_limit'])
    if 'minute' in query:
        fields['minute'] = number(query['minute'],'当日分钟',0,1439)
    return fields


def authorized(records, zone, group, actor, day):
    return any(row.get('kind') == 'authority' and row['zone'] == zone and row['group'] == group and
               actor in row['members'] and row['from_day'] <= day < row['until_day'] for row in records)


def permits_hours(value):
    if not isinstance(value,list) or not 1 <= len(value) <= 8:
        raise ValueError('须填写 1 至 8 个有效时段')
    windows = []
    for period in value:
        if not isinstance(period,list) or len(period) != 2:
            raise ValueError('需提供开始和结束分钟')
        first = number(period[0],'时段起点',0,1439)
        windows.append([first,number(period[1],'时段终点',first+1,1440)])
    windows.sort()
    if any(a[1] > b[0] for a,b in zip(windows,windows[1:])):
        raise ValueError('公告时段不得交叠')
    return windows
