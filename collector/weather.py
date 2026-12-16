#!/usr/bin/env python3
"""기상청 지상(ASOS) 일자료 — 쪽파 주산지(전라·충청) 날씨.

인증키: 공공데이터포털 키(key.txt 첫 줄, collect.py 와 같은 키). '기상청_지상(종관, ASOS) 일자료 조회서비스' 활용신청 필요.
사용:
    python weather.py                 # 2000년부터 어제까지 → data/weather_daily.csv (이어받기)
    python weather.py --start 2015    # 시작 연도 지정
    python weather.py --stations 165,175,261   # 관측소 직접 지정
CSV 열: date,stn_id,stn_name,avg_ta,min_ta,max_ta,rain_mm,rain_1h_max,snow_depth_cm,new_snow_cm,sun_hr,avg_rh,max_gust,hail(우박 1/0),phenomena
"""
import argparse, csv, datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request

BASE = 'https://apis.data.go.kr/1360000/AsosDalyInfoService/getWthrDataList'
HERE = os.path.dirname(os.path.abspath(__file__))
KST = dt.timezone(dt.timedelta(hours=9))
# 후보 관측소(번호: 기대 이름). 받을 때 실제 이름(stn_name)을 같이 기록하니 다르면 알 수 있음.
STATIONS = {
    # 전남·광주
    156: '광주', 165: '목포', 168: '여수', 169: '흑산도', 170: '완도', 174: '순천', 175: '진도(첨찰산)',
    252: '영광군', 258: '보성군', 259: '강진군', 260: '장흥', 261: '해남', 262: '고흥', 266: '광양시', 268: '진도군',
    # 전북
    140: '군산', 146: '전주', 172: '고창', 243: '부안', 244: '임실', 245: '정읍', 247: '남원', 251: '고창군', 254: '순창군',
    # 충남·대전·세종
    129: '서산', 133: '대전', 177: '홍성', 232: '천안', 235: '보령', 236: '부여', 238: '금산', 239: '세종',
    # 충북
    127: '충주', 131: '청주', 221: '제천', 226: '보은',
    # 제주
    184: '제주', 185: '고산', 188: '성산', 189: '서귀포',
}
FIELDS = ['date', 'stn_id', 'stn_name', 'avg_ta', 'min_ta', 'max_ta', 'rain_mm', 'rain_1h_max', 'snow_depth_cm', 'new_snow_cm',
          'sun_hr', 'avg_rh', 'max_gust', 'hail', 'phenomena']
SRC = {'avg_ta': 'avgTa', 'min_ta': 'minTa', 'max_ta': 'maxTa', 'rain_mm': 'sumRn', 'rain_1h_max': 'hr1MaxRn',
       'snow_depth_cm': 'ddMes', 'new_snow_cm': 'ddMefs', 'sun_hr': 'sumSsHr', 'avg_rh': 'avgRhm', 'max_gust': 'maxInsWs'}
# 일기현상(iscs) 글에서 뽑는 현상: 우박(멍 → 하품), 그 밖의 요약
PHEN = ['우박', '진눈깨비', '눈', '비', '뇌전', '서리', '안개']


class Fatal(Exception):
    pass


def load_key(arg):
    if arg:
        return arg
    p = os.path.join(HERE, 'key.txt')
    if os.path.exists(p):
        return open(p, encoding='utf-8-sig').readline().strip()
    return os.environ.get('DATA_GO_KR_KEY', '')


def enc_key(k):
    k = k.strip()
    if '%' in k:
        k = urllib.parse.unquote(k)
    return urllib.parse.quote(k, safe='')


def get(base, key, params, tries=6):
    url = base + '?serviceKey=' + enc_key(key) + '&' + urllib.parse.urlencode(params)
    last = None
    for t in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'jjokpa-weather/1.0'}), timeout=60) as r:
                text = r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            body = ''
            try:
                body = e.read().decode('utf-8', 'replace')[:300]
            except Exception:
                pass
            if e.code == 403:
                raise Fatal('403: 이 인증키로 "기상청_지상(종관, ASOS) 일자료 조회서비스" 활용신청이 안 되었거나 반영 전입니다. ' + body)
            if e.code == 401:
                raise Fatal('401: 인증키가 틀렸습니다. ' + body)
            if e.code == 429 and 'PER_SECOND' not in body:
                raise Fatal('429: 하루 호출 한도 초과. 내일 이어서 받으세요.')
            last = 'HTTP %s %s' % (e.code, body)
            time.sleep(3 * (t + 1))
            continue
        except Exception as e:
            last = e
            time.sleep(3 * (t + 1))
            continue
        try:
            obj = json.loads(text)
        except ValueError:
            if 'PER_SECOND' in text:
                last = '초당 한도'; time.sleep(5 * (t + 1)); continue
            if any(w in text for w in ('SERVICE_KEY', 'NOT_REGISTERED', 'ACCESS_DENIED', 'LIMITED')):
                raise Fatal('API 거절: ' + text[:300])
            last = '응답 해석 실패: ' + text[:200]; time.sleep(3); continue
        head = (obj.get('response') or {}).get('header') or {}
        code = str(head.get('resultCode', '00'))
        if code in ('03',) or 'NO_DATA' in str(head.get('resultMsg', '')).upper().replace('NODATA', 'NO_DATA'):
            return [], 0
        if code not in ('0', '00'):
            if code in ('20', '22', '30', '31', '32', '33', '12'):
                raise Fatal('API 오류 %s: %s' % (code, head.get('resultMsg')))
            last = 'API 오류 %s: %s' % (code, head.get('resultMsg')); time.sleep(5 * (t + 1)); continue
        body = (obj.get('response') or {}).get('body') or {}
        items = (body.get('items') or {})
        items = items.get('item', []) if isinstance(items, dict) else (items or [])
        if isinstance(items, dict):
            items = [items]
        time.sleep(0 if os.environ.get("WMOCK") else 0.25)
        return items, int(body.get('totalCount') or 0)
    raise RuntimeError('요청 실패: %s' % last)


def fetch(base, key, stn, start, end):
    out, page = [], 1
    while True:
        items, total = get(base, key, {'pageNo': page, 'numOfRows': 999, 'dataType': 'JSON', 'dataCd': 'ASOS', 'dateCd': 'DAY',
                                       'startDt': start.strftime('%Y%m%d'), 'endDt': end.strftime('%Y%m%d'), 'stnIds': stn})
        out += items
        if not items or page * 999 >= total:
            return out
        page += 1


def num(v):
    try:
        return '' if v in (None, '') else float(v)
    except (TypeError, ValueError):
        return ''


def main():
    ap = argparse.ArgumentParser(description='쪽파 주산지 날씨(ASOS 일자료) 수집')
    ap.add_argument('--key')
    ap.add_argument('--out', default=os.path.join(HERE, 'data'))
    ap.add_argument('--start', type=int, default=2000)
    ap.add_argument('--stations', help='쉼표로 구분한 관측소 번호(기본: 전라·충청 후보 전체)')
    ap.add_argument('--base-url', default=BASE, help=argparse.SUPPRESS)
    ap.add_argument('--today', help=argparse.SUPPRESS)
    a = ap.parse_args()
    key = load_key(a.key)
    if not key or 'PUT_YOUR_KEY' in key:
        sys.exit('인증키가 없습니다. key.txt 첫 줄에 공공데이터포털 인증키를 넣으세요.')
    stns = [int(s) for s in a.stations.split(',')] if a.stations else sorted(STATIONS)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(KST).date()
    last_day = today - dt.timedelta(days=1)
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, 'weather_daily.csv')
    rows = {}
    if os.path.exists(path) and 'hail' not in open(path, encoding='utf-8-sig').readline():
        print('예전 형식 날씨 파일 → 우박·강우강도·돌풍 항목을 넣으려고 처음부터 다시 받습니다.')
    elif os.path.exists(path):
        for r in csv.DictReader(open(path, encoding='utf-8-sig')):
            rows[(r['date'], int(r['stn_id']))] = r

    def save():
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for k in sorted(rows):
                w.writerow(rows[k])
        for i in range(5):
            try:
                os.replace(tmp, path); return True
            except PermissionError:
                time.sleep(2)
        print('  !! %s 가 다른 프로그램에 열려 있어 저장 못 함' % path)
        return False

    names = {}
    epath = os.path.join(a.out, 'weather_empty.json')   # 관측소가 없던 해: 다시 묻지 않음
    empty = set(json.load(open(epath))) if os.path.exists(epath) else set()
    try:
        for stn in stns:
            for y in range(a.start, today.year + 1):
                s, e = dt.date(y, 1, 1), min(dt.date(y, 12, 31), last_day)
                if s > e:
                    continue
                have = sum(1 for (d, st) in rows if st == stn and d[:4] == str(y))
                need = (e - s).days + 1
                recent = e >= last_day - dt.timedelta(days=10)
                if have >= need - 3 and not recent:
                    continue            # 이미 받은 해
                if '%d-%d' % (stn, y) in empty:
                    continue
                if recent:              # 올해는 최근 10일만 다시
                    s = max(s, last_day - dt.timedelta(days=10)) if have else s
                items = fetch(a.base_url, key, stn, s, e)
                if not items and not recent and not have:
                    empty.add('%d-%d' % (stn, y))
                    json.dump(sorted(empty), open(epath, 'w'))
                for it in items:
                    d = str(it.get('tm', ''))[:10]
                    if not d:
                        continue
                    r = {'date': d, 'stn_id': stn, 'stn_name': it.get('stnNm', '')}
                    for k, src in SRC.items():
                        r[k] = num(it.get(src))
                    iscs = str(it.get('iscs') or '')
                    r['hail'] = 1 if '우박' in iscs else 0
                    r['phenomena'] = '/'.join(w for w in PHEN if '{' + w in iscs or w + '}' in iscs)
                    rows[(d, stn)] = r
                    names[stn] = it.get('stnNm', '')
                print('%s(%d) %d년: %d일' % (names.get(stn) or STATIONS.get(stn, '?'), stn, y, len(items)), flush=True)
            save()
    except KeyboardInterrupt:
        print('\n[중단] 받은 데까지 저장합니다.')
    except Fatal as e:
        print('\n[중단] %s' % e); save(); sys.exit(2)
    except RuntimeError as e:
        print('\n[중단] %s' % e); save(); sys.exit(3)
    save()
    wrong = ['%d: 기대 %s / 실제 %s' % (s, STATIONS.get(s), n) for s, n in names.items() if STATIONS.get(s) and n and STATIONS[s].split('(')[0].rstrip('군시') not in n]
    print('완료: %s (%d행)' % (path, len(rows)))
    if wrong:
        print('관측소 이름이 예상과 다른 곳(확인 필요): ' + '; '.join(wrong))
    missing = [s for s in stns if s not in names and not any(st == s for (_, st) in rows)]
    if missing:
        print('자료가 없던 관측소 번호: %s' % missing)


if __name__ == '__main__':
    main()
