#!/usr/bin/env python3
"""横浜・川崎の大きな会場の催し（コンサート・試合など）を集めて public/events.json を作る。

GitHub Actions（.github/workflows/pages.yml）が毎月1日と push のたびにこれを動かしてから公開する。手元でも動く:
  python3 tools/fetch_events.py            # public/events.json に書く
  python3 tools/fetch_events.py --days 45  # 何日先まで（既定 60）

取るもの（どれも公開されている予定表。1日1回だけ読む）:
  - Kアリーナ横浜・横浜アリーナ・ぴあアリーナMM・横浜BUNTAI・日産スタジアム：各会場の公式の予定ページ
  - 川崎市のイベント：川崎市のイベント情報オープンデータ（CC BY 2.1 JP）。祭り・観光と、大きな会場のものだけ
  - data/events_manual.csv：手で足す催し（等々力の試合など、上で取れないもの）

ある会場のページの形が変わって読めなくなっても、ほかの会場は出す（読めなかった会場は ok:false で残す）。
終わる時刻は「始まり＋会場ごとの目安」。公式の終演時刻ではない。
標準ライブラリだけで動く。
"""
import argparse
import csv
import datetime as dt
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = 'Mozilla/5.0 (nagashi-navi events; once a day)'
JST = dt.timezone(dt.timedelta(hours=9))

# 会場（位置は会場の入口あたり。アプリの地図とナビに使う）。dur は始まりから終わりまでの目安（分）
VENUES = {
    'Kアリーナ横浜': {'ll': [35.4653, 139.6297], 'dur': 150, 'url': 'https://k-arena.com/schedule/'},
    '横浜アリーナ': {'ll': [35.5126, 139.6198], 'dur': 150, 'url': 'https://www.yokohama-arena.co.jp/event'},
    'ぴあアリーナMM': {'ll': [35.4618, 139.6330], 'dur': 150, 'url': 'https://pia-arena-mm.jp/event/'},
    '横浜BUNTAI': {'ll': [35.4436, 139.6392], 'dur': 135, 'url': 'https://yokohama-buntai.jp/event/'},
    '日産スタジアム': {'ll': [35.5100, 139.6063], 'dur': 120, 'url': 'https://www.nissan-stadium.jp/calendar/'},
}


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ja'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def text_lines(s):
    s = re.sub(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>', '', s)
    s = re.sub(r'(?s)<[^>]+>', '\n', s)
    s = html.unescape(s).replace('\u3000', ' ')
    return [l.strip() for l in s.split('\n') if l.strip()]


def hm(s):
    m = re.search(r'(\d{1,2})[:：](\d{2})', s or '')
    return f'{int(m[1])}:{m[2]}' if m else None


def months(today, n=3):
    y, m = today.year, today.month
    for _ in range(n):
        yield y, m
        m += 1
        if m > 12:
            y, m = y + 1, 1


def ev(d, venue, title, start=None, kind='', url=''):
    return {'d': d, 'v': venue, 't': re.sub(r'\s+', ' ', title).strip()[:80], 's': start, 'k': kind, 'u': url}


# ---------- 会場ごと ----------
def k_arena(today):
    out = []
    for page in (1, 2):
        j = json.loads(get(f'https://k-arena.com/wp-json/wp/v2/schedule?per_page=100&page={page}&_fields=slug,title,link,content'))
        for e in j:
            m = re.match(r'(\d{4})(\d{2})(\d{2})', e.get('slug', ''))
            if not m:
                continue
            title = html.unescape(re.sub(r'<[^>]+>', ' ', e['title']['rendered']))
            body = ' '.join(text_lines(e.get('content', {}).get('rendered', '')))
            if '企業利用' in title or not title.strip():
                continue
            st = re.search(r'START\s*(\d{1,2}:\d{2})|開演\s*[:：]?\s*(\d{1,2}:\d{2})', body)
            out.append(ev(f'{m[1]}-{m[2]}-{m[3]}', 'Kアリーナ横浜', title, st and (st[1] or st[2]), 'ライブ', e.get('link', '')))
    # 始まりの時刻は一覧のデータに無いので、近い日（60日先まで）の公演ページを1つずつ読む
    lim = (today + dt.timedelta(days=60)).isoformat()
    for o in out:
        if not o['s'] and o['u'] and today.isoformat() <= o['d'] <= lim:
            try:
                o['s'] = hm(next((x for x in text_lines(get(o['u'])) if re.search(r'START\s*\d', x)), '').split('START')[-1])
            except Exception:
                pass
        if len(j) < 100:
            break
    return out


def yokohama_arena(today):
    out = []
    for y, m in months(today):
        url = f'https://www.yokohama-arena.co.jp/event/{y}-{m:02d}'
        L = text_lines(get(url))
        for i, l in enumerate(L):
            if not re.fullmatch(r'\d{4}\.\d{2}\.\d{2}', l):
                continue
            blk = L[i + 1:i + 10]
            stop = next((j for j, x in enumerate(blk) if re.fullmatch(r'\d{4}\.\d{2}\.\d{2}', x) or x.startswith('過去のイベント')), len(blk))
            blk = blk[:stop]
            names = [x for x in blk if not re.match(r'(開場|開演|終演)', x)]
            st = next((hm(x) for x in blk if x.startswith('開演')), None)
            kind, title = (names[0], names[1]) if len(names) >= 2 else ('', names[0] if names else '')
            if title:
                out.append(ev(l.replace('.', '-'), '横浜アリーナ', title, st, 'ライブ' if 'コンサート' in kind else kind, url))
    return out


def pia_arena(today):
    out = []
    for y, m in months(today):
        url = f'https://pia-arena-mm.jp/event/?p1={y}&p2={m:02d}'
        L = text_lines(get(url))
        days = [i for i, l in enumerate(L) if re.fullmatch(r'\d{2}\.\d{2}', l) and i + 1 < len(L) and re.fullmatch(r'[A-Z]{3}', L[i + 1])]
        for n, i in enumerate(days):
            mm, dd = map(int, L[i].split('.'))
            if mm != m:
                continue
            end = days[n + 1] if n + 1 < len(days) else min(i + 6, len(L))
            names = [x for x in L[i + 2:end] if not re.fullmatch(r'[A-Z]{3}|\d{1,2}', x)][:3]
            if not names or names[0] == 'PRIVATE':
                continue
            out.append(ev(f'{y}-{mm:02d}-{dd:02d}', 'ぴあアリーナMM', ' '.join(names[:2]), None, 'ライブ', url))
    return out


def buntai(today):
    out = []
    isd = lambda x: re.fullmatch(r'(\d{1,2})\.(\d{1,2})', x)
    for y, m in months(today):
        url = f'https://yokohama-buntai.jp/event/?y={y}&m={m}'
        L = text_lines(get(url))
        i = 0
        while i < len(L):
            if not (isd(L[i]) and int(L[i].split('.')[0]) in (m, m % 12 + 1) and i > 0 and not isd(L[i - 1])):
                i += 1
                continue
            ds = []  # 12.26 12.27 のように日付が続くときは、同じ催しの複数日
            while i < len(L) and isd(L[i]):
                ds.append(L[i]); i += 1
            k = i
            while k < len(L) and L[k] != '公演時間' and not isd(L[k]) and k - i < 4:
                k += 1
            title = ' '.join(L[i:k][:2])
            st = None
            if k < len(L) and L[k] == '公演時間':
                tl = []
                for x in L[k + 1:k + 6]:
                    if x in ('料金', '出演者', '公式サイト'):
                        break
                    tl.append(x)
                pick = next((x for x in tl if re.search(r'開始|開演|TIPOFF|START', x)), None) or next((x for x in tl if '開場' not in x), '')
                st = hm(pick)
            if title:
                sport = bool(re.search(r'B\.LEAGUE|vs|ＶＳ|K-1|WRESTLING|プロレス|ボクシング|ONE ', title, re.I))
                for dstr in ds:
                    mm, dd = map(int, dstr.split('.'))
                    yy = y + 1 if mm < m else y
                    out.append(ev(f'{yy}-{mm:02d}-{dd:02d}', '横浜BUNTAI', title, st, 'スポーツ' if sport else 'ライブ', url))
            i = k + 1
    return out


def nissan(today):
    out = []
    for q in ('', '?m=x', '?m=a'):
        url = 'https://www.nissan-stadium.jp/calendar/' + q
        s = get(url)
        L = text_lines(s)
        try:
            k = next(i for i, l in enumerate(L) if l.startswith('※下記の予定表'))
            ym = [l for l in L[:k] if re.fullmatch(r'\d{4}年\d{1,2}月', l)][-1]
        except (StopIteration, IndexError):
            continue
        y, m = map(int, re.findall(r'\d+', ym))
        for row in re.findall(r'(?is)<tr[^>]*>(.*?)</tr>', s):
            d = re.search(r'<th[^>]*>\s*(\d{1,2})\s*</th>', row)
            if not d:
                continue
            cells = re.findall(r'(?is)<td[^>]*>(.*?)</td>', row)
            if len(cells) < 2 or '日産スタジアム' not in cells[1]:
                continue
            for a in re.findall(r'(?is)<a href="detail[^"]*">(.*?)<', cells[0]):
                t = html.unescape(a).strip()
                if t and not re.search(r'ツアー|個人利用|休業|耐久リレー', t):
                    kind = 'スポーツ' if re.search(r'リーグ|vs|ＶＳ|杯|選手権|代表', t) else '催し'
                    out.append(ev(f'{y}-{m:02d}-{int(d[1]):02d}', '日産スタジアム', t, None, kind, url))
    return out


def kawasaki(today, until):
    """川崎市のイベント情報オープンデータ。祭り・観光と、大きな会場のものだけ"""
    big = re.compile(r'等々力|とどろき|カルッツ|ミューザ|川崎競馬|チッタ|川崎大師|スポーツ・文化総合センター')
    out, page = [], 1
    while page <= 10:
        j = json.loads(get(f'https://eventapp.city.kawasaki.jp/data/api/v1/events?format=JSON&from={today}&to={until}&page={page}'))
        for e in j.get('event_data', []):
            ty = e.get('type1', '') or ''
            if not (re.search(r'祭り|観光', ty) or big.search(e.get('place', '') + (e.get('place_adr') or ''))):
                continue
            if (e.get('place') or '') in ('その他', '東京都', 'オンライン', '横浜市'):
                continue
            # 毎日・毎週の講座や募集は、人の流れにならないので外す
            if re.search(r'募集|講座|教室|相談|作品展|展示|講習|説明会|体験会', e.get('title', '')) or len(e.get('date_list') or []) > 4:
                continue
            try:
                ll = [round(float(e['place_lat']), 5), round(float(e['place_lon']), 5)]
            except (TypeError, ValueError, KeyError):
                ll = None
            for x in e.get('date_list') or []:
                d = x.get('date', '')
                if today.isoformat() <= d <= until.isoformat():
                    o = ev(d, (e.get('place') or '川崎市内').strip()[:30], e.get('title', ''), hm(x.get('time_from')), '祭り' if '祭り' in ty else '催し', e.get('open_url') or '')
                    o['e'] = hm(x.get('time_to'))
                    o['ll'] = ll
                    o['src'] = '川崎市'
                    out.append(o)
        if page >= int(j.get('total_pages') or 1):
            break
        page += 1
    return out


def manual():
    p = ROOT / 'data' / 'events_manual.csv'
    if not p.exists():
        return []
    out = []
    with open(p, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if not (r.get('日付') and r.get('会場') and r.get('名前')):
                continue
            o = ev(r['日付'].strip().replace('/', '-'), r['会場'].strip(), r['名前'], hm(r.get('開始')), (r.get('種類') or '').strip(), (r.get('URL') or '').strip())
            if hm(r.get('終わり')):
                o['e'] = hm(r.get('終わり'))
            try:
                o['ll'] = [float(r['緯度']), float(r['経度'])]
            except (KeyError, TypeError, ValueError):
                pass
            out.append(o)
    return out


def add_end(o):
    if o.get('e') or not o.get('s'):
        return
    v = VENUES.get(o['v'], {})
    h, m = map(int, o['s'].split(':'))
    t = h * 60 + m + v.get('dur', 120)
    o['e'] = f'{t // 60}:{t % 60:02d}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=60)
    ap.add_argument('-o', '--out', default=str(ROOT / 'public' / 'events.json'))
    a = ap.parse_args()
    today = dt.datetime.now(JST).date()
    until = today + dt.timedelta(days=a.days)
    src, items = [], []
    for name, fn in [('Kアリーナ横浜', k_arena), ('横浜アリーナ', yokohama_arena), ('ぴあアリーナMM', pia_arena),
                     ('横浜BUNTAI', buntai), ('日産スタジアム', nissan)]:
        try:
            got = [x for x in fn(today) if today.isoformat() <= x['d'] <= until.isoformat()]
            items += got
            src.append({'name': name, 'ok': True, 'n': len(got), 'url': VENUES[name]['url']})
        except Exception as e:  # 1つの会場が読めなくても、ほかは出す
            src.append({'name': name, 'ok': False, 'n': 0, 'url': VENUES[name]['url'], 'err': str(e)[:120]})
    try:
        got = kawasaki(today, until)
        items += got
        src.append({'name': '川崎市のイベント情報', 'ok': True, 'n': len(got), 'url': 'https://www.city.kawasaki.jp/170/page/0000111012.html'})
    except Exception as e:
        src.append({'name': '川崎市のイベント情報', 'ok': False, 'n': 0, 'url': 'https://www.city.kawasaki.jp/170/page/0000111012.html', 'err': str(e)[:120]})
    got = [x for x in manual() if today.isoformat() <= x['d'] <= until.isoformat()]
    items += got
    if got:
        src.append({'name': '手で足した催し', 'ok': True, 'n': len(got)})
    seen, uniq = set(), []
    for o in items:
        add_end(o)
        if o.get('ll') is None:
            o.pop('ll', None)
        k = (o['d'], o['v'], o['t'])
        if k not in seen:
            seen.add(k)
            uniq.append(o)
    uniq.sort(key=lambda o: (o['d'], o.get('s') or '99:99', o['v']))
    out = {'v': 1, 'made': dt.datetime.now(JST).strftime('%Y-%m-%d %H:%M'), 'from': today.isoformat(), 'to': until.isoformat(),
           'venues': {k: {'ll': v['ll']} for k, v in VENUES.items()}, 'sources': src, 'items': uniq}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    for s in src:
        print(('OK ' if s['ok'] else 'NG ') + s['name'], s['n'], s.get('err', ''))
    print(f'{len(uniq)} 件 → {a.out}')
    if not any(s['ok'] and s['n'] for s in src):
        sys.exit('どこからも取れませんでした')


if __name__ == '__main__':
    main()
