#!/usr/bin/env python3
"""KAMIS(농산물유통정보) 쪽파 도매가격 — 과거 자료용.

인증: kamis_key.txt  1줄째 = 요청자 ID(cert_id, KAMIS 아이디), 2줄째 = 인증키(cert_key)
사용:
    python kamis.py --diagnose      # 품종·지역·등급·과거 기간 확인 → kamis_diagnose.txt
    python kamis.py                 # 과거 자료 받기 → data/kamis_daily.csv
CSV 열: date,region,grade,kind,price_per_kg  (KAMIS 도매 = 중도매인 판매가격, kg 환산)
"""
import argparse, csv, datetime as dt, json, os, sys, time, urllib.parse, urllib.request

BASES = [os.environ['KAMIS_BASE']] if os.environ.get('KAMIS_BASE') else ['https://www.kamis.or.kr/service/price/xml.do', 'http://www.kamis.or.kr/service/price/xml.do']
REGIONS = [('', '전국평균'), ('1101', '서울'), ('2100', '부산'), ('2200', '대구'), ('2401', '광주'), ('2501', '대전')]
GRADES = [('04', '상품'), ('05', '중품')]
HERE = os.path.dirname(os.path.abspath(__file__))


def load_key():
    p = os.path.join(HERE, 'kamis_key.txt')
    if not os.path.exists(p):
        sys.exit('kamis_key.txt 가 없습니다. 1줄째 KAMIS 아이디, 2줄째 인증키를 넣어 같은 폴더에 저장하세요.')
    lines = [l.strip() for l in open(p, encoding='utf-8-sig').read().splitlines() if l.strip()]
    if not lines:
        sys.exit('kamis_key.txt 가 비어 있습니다.')
    if len(lines) == 1:          # 소셜 로그인 등으로 아이디를 모를 때: 인증키만 → 아이디 칸 비우고 시도
        print('  (kamis_key.txt 에 인증키만 있음 → 아이디 없이 시도합니다)')
        return '', lines[0]
    return lines[0], lines[1]


def call(cid, ckey, action, params, tries=4):
    q = dict(action=action, p_cert_id=cid, p_cert_key=ckey, p_returntype='json')
    q.update({k: v for k, v in params.items() if v is not None})
    last = None
    for t in range(tries):
        for base in BASES:
            url = base + '?' + urllib.parse.urlencode(q)
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'jjokpa-kamis/1.0'})
                with urllib.request.urlopen(req, timeout=60) as r:
                    text = r.read().decode('utf-8', 'replace')
                time.sleep(0.0 if os.environ.get("KAMIS_BASE") else 0.4)
                try:
                    return json.loads(text), text
                except ValueError:
                    return None, text
            except Exception as e:
                last = e
        time.sleep(2 * (t + 1))
    raise RuntimeError('KAMIS 요청 실패: %s' % last)


def rows_of(obj):
    """응답에서 가격 행 목록을 꺼냄. 형식이 조금 달라도 견디게."""
    if not isinstance(obj, dict):
        return [], 'JSON 아님'
    data = obj.get('data', obj)
    if isinstance(data, list):        # 오류 시 ["001"] 같은 형태
        return [], 'data=%s' % data[:3]
    code = str(data.get('error_code', ''))
    items = data.get('item', [])
    if isinstance(items, dict):
        items = [items]
    return (items if isinstance(items, list) else []), code


def num(s):
    try:
        return float(str(s).replace(',', '').strip())
    except ValueError:
        return None


def period(cid, ckey, start, end, kind, grade, region, convert='Y', action='periodProductList'):
    obj, text = call(cid, ckey, action, {
        'p_productclscode': '02', 'p_startday': start, 'p_endday': end,
        'p_itemcategorycode': '200', 'p_itemcode': '246', 'p_kindcode': kind,
        'p_productrankcode': grade, 'p_countycode': region or None, 'p_countrycode': region or None, 'p_convert_kg_yn': convert})
    items, code = rows_of(obj)
    return items, code, text


def parse_items(items, want_region, start=None, end=None):
    """KAMIS 행 → [(날짜, 지역, kg당 가격)]. 지역 행 중 원하는 것만(평균/최고/최저 제외)."""
    out = []
    for it in items:
        cn = str(it.get('countyname', '')).strip()
        if want_region == '전국평균':
            if cn not in ('평균', '전국평균', '전국'):
                continue
        elif cn != want_region and want_region not in cn:
            continue
        y, md = str(it.get('yyyy', '')).strip(), str(it.get('regday', '')).strip()
        p = num(it.get('price'))
        if not (y and md and p):
            continue
        try:
            d = dt.date(int(y), int(md[:2]), int(md[3:5])).isoformat()
        except ValueError:
            continue
        if (start and d < start) or (end and d > end):
            continue          # KAMIS가 요청 기간을 무시하고 다른 기간을 돌려준 경우 버림
        out.append((d, want_region, p))
    return out


def diagnose(cid, ckey):
    out = []

    def say(s=''):
        print(s, flush=True); out.append(s)

    today = dt.date.today()
    a, b = (today - dt.timedelta(days=30)).isoformat(), (today - dt.timedelta(days=2)).isoformat()
    say('== 0. 인증 확인 (아이디 %s, 인증키 %s…%s) ==' % (repr(cid), ckey[:4], ckey[-4:]))
    obj, text = call(cid, ckey, 'periodProductList', {'p_productclscode': '02', 'p_startday': a, 'p_endday': b,
                     'p_itemcategorycode': '200', 'p_itemcode': '246', 'p_kindcode': '02', 'p_productrankcode': '04', 'p_convert_kg_yn': 'Y'})
    items, code = rows_of(obj)
    say('  결과코드 %s, %d행%s' % (code, len(items), '  ← 900 = 인증 실패(아이디/인증키 조합이 틀림)' if '900' in str(code) else ''))
    if '900' in str(code):
        say('  → kamis_key.txt 1줄째에 KAMIS 아이디를 넣어 다시 실행하세요. 아래 항목은 건너뜁니다.')
        open(os.path.join(HERE, 'kamis_diagnose.txt'), 'w', encoding='utf-8-sig').write('\n'.join(out) + '\n')
        return
    say('  응답 앞부분: ' + text.replace(ckey, ckey[:4] + '…(가림)')[:400].replace('\n', ' '))
    say('')
    say('== 1. 파(246) 품종 코드별 이름 (%s ~ %s, 도매, 전국) ==' % (a, b))
    kinds = []
    for k in ['00', '01', '02', '03', '04', '05', '06']:
        items, code, text = period(cid, ckey, a, b, k, '04', '')
        names = sorted({'%s / %s' % (i.get('itemname'), i.get('kindname')) for i in items if i.get('kindname')})
        say('  품종 %s: 결과코드 %s, %d행  %s' % (k, code, len(items), ', '.join(names)[:120]))
        if not items and k == '00':
            say('    원문 앞부분: ' + text.replace(ckey, ckey[:4] + '…(가림)')[:300].replace('\n', ' '))
        if any('쪽파' in n for n in names):
            kinds.append(k)
    kind = kinds[0] if kinds else '02'
    say('  → 쪽파 품종 코드: %s' % ', '.join(kinds or ['(못 찾음, 02로 시험)']))
    say('')
    say('== 2. 지역·등급별 (%s, 품종 %s) ==' % (a + '~' + b, kind))
    for rc, rn in REGIONS:
        for gc, gn in GRADES:
            items, code, _ = period(cid, ckey, a, b, kind, gc, rc)
            got = parse_items(items, rn)
            ex = ('  예: %s %s원/kg' % (got[-1][0], int(got[-1][2]))) if got else ''
            mk = sorted({str(i.get('marketname', '')) for i in items if i.get('marketname')})
            say('  %-6s %s: %2d일%s  시장: %s' % (rn, gn, len(got), ex, ', '.join(mk)[:60]))
    say('')
    say('== 3. 과거 기간 (전국평균·상품, 해마다 1월·7월 각 3주) ==')
    first = None
    for y in [2000, 2005, 2008, 2010, 2012, 2014, 2016, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026]:
        res = []
        for m in (1, 7):
            s = dt.date(y, m, 5)
            if s >= today:
                break
            e = s + dt.timedelta(days=20)
            items, code, _ = period(cid, ckey, s.isoformat(), e.isoformat(), kind, '04', '')
            allr = parse_items(items, '전국평균')
            inr = parse_items(items, '전국평균', s.isoformat(), e.isoformat())
            rng = ('%s~%s' % (allr[0][0], allr[-1][0])) if allr else '-'
            res.append('%d월: 요청기간 안 %d일 (돌려받은 날짜 %s)' % (m, len(inr), rng))
            n = len(inr)
            if n and first is None:
                first = y
        say('  %d년  %s' % (y, '  '.join(res)))
    say('  → 요청 기간 안 자료가 나오는 가장 이른 해(시험한 해 중): %s' % first)
    say('')
    say('== 4. 다른 조회 방식으로 과거가 나오는지 ==')
    # 4-1) 신) 기간별 도매가격
    for y in (2015, 2020, 2024):
        s0, e0 = '%d-01-05' % y, '%d-01-25' % y
        obj, text = call(cid, ckey, 'periodWholesaleProductList', {'p_startday': s0, 'p_endday': e0, 'p_itemcategorycode': '200',
                         'p_itemcode': '246', 'p_kindcode': '02', 'p_productrankcode': '04', 'p_convert_kg_yn': 'Y'})
        items, code = rows_of(obj)
        ds = sorted({'%s-%s' % (i.get('yyyy'), str(i.get('regday', '')).replace('/', '-')) for i in items if i.get('yyyy')})
        say('  신)기간별 도매 %d년 1월: 결과 %s, %d행, 날짜 %s ~ %s' % (y, code, len(items), ds[0] if ds else '-', ds[-1] if ds else '-'))
        if y == 2015:
            say('    원문: ' + text.replace(ckey, ckey[:4] + '…')[:300].replace('\n', ' '))
    # 4-1b) 신) 방식 지역별
    for rc, rn in REGIONS:
        items, code, _ = period(cid, ckey, '2018-01-05', '2018-01-25', kind, '04', rc, action='periodWholesaleProductList')
        got = parse_items(items, rn, '2018-01-05', '2018-01-25')
        cns = sorted({str(i.get('countyname')) for i in items})
        say('  신)기간별 도매 2018년 1월 %s: %d일  (응답 지역명: %s)' % (rn, len(got), ', '.join(cns)[:80]))
    # 4-2) 월별 도매가격(월평균, 여러 해)
    for yy in ('2015', '2025'):
        obj, text = call(cid, ckey, 'monthlySalesList', {'p_yyyy': yy, 'p_period': '10', 'p_itemcategorycode': '200', 'p_itemcode': '246',
                         'p_kindcode': '02', 'p_graderank': '1', 'p_countycode': '', 'p_convert_kg_yn': 'Y'})
        say('  월별(p_yyyy=%s, 10년): %s' % (yy, text.replace(ckey, ckey[:4] + '…')[:500].replace('\n', ' ')))
    p = os.path.join(HERE, 'kamis_diagnose.txt')
    open(p, 'w', encoding='utf-8-sig').write('\n'.join(out) + '\n')
    say('')
    say('결과를 %s 에 저장했습니다.' % p)


def collect(cid, ckey, out_dir, start_year, kind):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, 'kamis_daily.csv')
    rows = {}
    if os.path.exists(path):
        for r in csv.DictReader(open(path, encoding='utf-8-sig')):
            rows[(r['date'], r['region'], r['grade'])] = r
    today = dt.date.today()
    for y in range(start_year, today.year + 1):
        for rc, rn in REGIONS:
            for gc, gn in GRADES:
                s, e = dt.date(y, 1, 1), min(dt.date(y, 12, 31), today)
                if s > today:
                    continue
                have = sum(1 for (d, r, g) in rows if r == rn and g == gn and d[:4] == str(y))
                if y < today.year and have >= 150:
                    continue          # 이미 받은 해(올해만 매번 새로)
                # 반년씩 나눠 요청(한 번에 1년까지라는 안내가 있어 여유 있게)
                for a, b in ((s, min(dt.date(y, 6, 30), e)), (dt.date(y, 7, 1), e)):
                    if a > b:
                        continue
                    items, code, _ = period(cid, ckey, a.isoformat(), b.isoformat(), kind, gc, rc, action='periodWholesaleProductList')
                    for d, r, p in parse_items(items, rn, a.isoformat(), b.isoformat()):
                        rows[(d, r, gn)] = {'date': d, 'region': r, 'grade': gn, 'kind': kind, 'price_per_kg': round(p, 1)}
                print('%d %s %s: 누적 %d행' % (y, rn, gn, len(rows)), flush=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['date', 'region', 'grade', 'kind', 'price_per_kg'])
            w.writeheader()
            for k in sorted(rows):
                w.writerow(rows[k])
        os.replace(tmp, path)
    print('완료: %s (%d행)' % (path, len(rows)))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--diagnose', action='store_true')
    ap.add_argument('--start', type=int, default=2000)
    ap.add_argument('--kind', default='02')
    ap.add_argument('--out', default=os.path.join(HERE, 'data'))
    a = ap.parse_args()
    cid, ckey = load_key()
    try:
        if a.diagnose:
            diagnose(cid, ckey)
        else:
            collect(cid, ckey, a.out, a.start, a.kind)
    except KeyboardInterrupt:
        print('\n[중단] 받은 해까지는 저장되어 있습니다.')
    except RuntimeError as e:
        print('\n[중단] %s' % e); sys.exit(3)
