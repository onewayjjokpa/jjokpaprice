#!/usr/bin/env python3
"""쪽파 도매시장 정산 자료 수집기 (인증키 하나로 장기 자료를 모아 CSV로 저장)

자료: 공공데이터포털 '한국농수산식품유통공사_전국 공영도매시장 정산정보' (B552845/katSale/trades)
필요: 파이썬 3.8 이상 (추가 설치 없음)

사용:
    python collect.py --key "인증키"             # 처음: 자료가 있는 첫해부터 어제까지 / 다음부터: 빠진 날 + 최근 7일만
    python collect.py --key "인증키" --raw       # 원자료(쪽파 모든 행)도 raw/ 에 월별 .csv.gz 로 보관
  인증키는 환경변수 DATA_GO_KR_KEY 로 줘도 됨.

만드는 파일 (기본 폴더 data/):
    jjokpa_daily.csv   날짜·시장·품종별 합계 (전체 기간)  ← 앱 첫 설치 때 받는 파일
    jjokpa_recent.csv  최근 45일만                       ← 앱이 매일 받는 작은 파일
    state.json         품목 코드, 받은 날짜 목록
CSV 열: date,market_code,market,variety,total_won,total_kg,rows   (kg 또는 g 단위 거래만 합산)
"""
import argparse, csv, datetime as dt, gzip, json, os, sys, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = 'https://apis.data.go.kr/B552845/katSale/trades'
ROWS = 1000
KST = dt.timezone(dt.timedelta(hours=9))
FIELDS = ['date', 'market_code', 'market', 'variety', 'grade', 'total_won', 'total_kg', 'rows']
PFIELDS = ['date', 'market_code', 'variety', 'plor', 'total_won', 'total_kg']   # 출하지(산지)별
ORIGIN = 'https://apis.data.go.kr/B552845/katOrigin/trades'
# 두 API: 정산(2018~, 최근까지) · 원천(2015~, 낙찰 건별, 출하지 있음). 하루 한도는 API마다 따로.
API_CONF = {'settle': dict(base=BASE, prefix='jjokpa', state='state.json', raw='raw', start='2018-01-01'),
            'origin': dict(base=ORIGIN, prefix='origin', state='state_origin.json', raw='raw_origin', start='2015-01-01')}


STOP = threading.Event()   # 중지 요청 시 재시도 대기도 끊음


class RateLimit:
    """초당 호출 수 제한. 초당 한도 오류가 나면 절반으로 줄임."""
    def __init__(self, rps):
        self.rps, self.lock, self.next = float(rps), threading.Lock(), 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + 1.0 / self.rps
        if t > now:
            time.sleep(t - now)

    def slow_down(self):
        with self.lock:
            if self.rps > 1:
                self.rps = max(1.0, self.rps / 2)
                print('  (초당 한도 → 속도를 초당 %.1f회로 줄임)' % self.rps, flush=True)


RATE = RateLimit(4)


class Fatal(Exception):
    pass


class Retry(Exception):
    def __init__(self, msg, wait):
        super().__init__(msg)
        self.wait = wait


def norm(s):
    return ''.join(str(s or '').split())


def enc_key(k):
    # Encoding 키(%2B 등)든 Decoding 키든 한 번 풀었다가 다시 인코딩 → 어느 쪽을 넣어도 같은 결과
    k = k.strip().strip('"').strip()
    if '%' in k:
        k = urllib.parse.unquote(k)
    return urllib.parse.quote(k, safe='')


def get_page(base, key, q, page):
    parts = ['serviceKey=' + enc_key(key), 'pageNo=%d' % page, 'numOfRows=%d' % ROWS, 'returnType=json']
    parts += ['%s=%s' % (k, urllib.parse.quote(str(v), safe='')) for k, v in q.items()]
    url = base + '?' + '&'.join(parts)
    last = None
    for attempt in range(6):
        try:
            RATE.wait()
            req = urllib.request.Request(url, headers={'User-Agent': 'jjokpa-collector/1.0'})
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode('utf-8', 'replace')
            return parse(text)
        except Fatal:
            raise
        except Retry as e:
            last = e
            if 'PER_SECOND' in str(e) or '초당' in str(e):
                RATE.slow_down()
            if STOP.wait(e.wait * (attempt + 1)):
                raise RuntimeError('중지됨')
            continue
        except urllib.error.HTTPError as e:
            body = ''
            try:
                body = e.read().decode('utf-8', 'replace')[:300]
            except Exception:
                pass
            if e.code == 403:
                raise Fatal('403 Forbidden: 이 인증키로 "한국농수산식품유통공사_전국 공영도매시장 정산정보" API 활용신청이 '
                            '안 되어 있거나 아직 반영되지 않았습니다.\n'
                            '  → data.go.kr 마이페이지 > 데이터활용 > Open API > 활용신청 현황에서 이 API가 "승인"인지 확인하세요.\n'
                            '  → 방금 신청했다면 반영까지 1~2시간 걸릴 수 있습니다. 응답: %s' % body)
            if e.code == 401:
                raise Fatal('401 Unauthorized: 인증키가 틀렸습니다. 마이페이지의 일반 인증키(Decoding)를 앞뒤 공백 없이 그대로 넣으세요. 응답: %s' % body)
            if e.code == 429:
                if 'PER_SECOND' in body or '초당' in body:
                    RATE.slow_down()
                    last = '초당 한도'
                    if STOP.wait(3 * (attempt + 1)):
                        raise RuntimeError('중지됨')
                    continue
                raise Fatal('429: 하루 호출 한도를 넘었습니다. 내일 다시 실행하면 이어서 받습니다. 응답: %s' % body)
            last = 'HTTP %s %s' % (e.code, body)
            time.sleep(1.5 * (attempt + 1))
        except Exception as e:  # 네트워크·일시 오류는 다시
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError('요청 실패: %s' % last)


def parse(text):
    try:
        obj = json.loads(text)
    except ValueError:
        if 'PER_SECOND' in text:
            raise Retry('초당 호출 한도 초과', 10)
        bad = any(w in text for w in ('SERVICE_KEY', 'NOT_REGISTERED', 'LIMITED', 'DEADLINE', 'ACCESS_DENIED'))
        msg = text[:300].replace('\n', ' ')
        if bad:
            raise Fatal('API 거절: ' + msg)
        raise RuntimeError('응답 해석 실패: ' + msg)
    if 'OpenAPI_ServiceResponse' in obj and 'PER_SECOND' in json.dumps(obj):
        raise Retry('초당 호출 한도 초과', 10)
    if 'OpenAPI_ServiceResponse' in obj:
        raise Fatal('API 거절: %s' % json.dumps(obj['OpenAPI_ServiceResponse'], ensure_ascii=False)[:300])
    head = (obj.get('response') or {}).get('header') or {}
    code = str(head.get('resultCode', '0')).strip()
    if code in ('03',) or 'NODATA' in str(head.get('resultMsg', '')).upper():
        return [], 0                                  # 그날 자료 없음
    if code not in ('0', '00', '000'):
        msg = 'API 오류 %s: %s' % (code, head.get('resultMsg'))
        if code in ('20', '22', '30', '31', '32', '33', '12'):
            raise Fatal(msg)                          # 키·권한·하루 한도: 멈춤
        raise Retry(msg, 10 if code == '23' else 3)   # 초당 한도·일시 오류: 쉬었다 다시
    body = (obj.get('response') or {}).get('body') or {}
    items = body.get('items') or []
    if isinstance(items, dict):
        items = items.get('item', [])
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []
    return items, int(body.get('totalCount') or 0)


def get_all(base, key, q, max_pages=40):
    out = []
    for page in range(1, max_pages + 1):
        items, total = get_page(base, key, q, page)
        out += items
        if not items or page * ROWS >= total:
            break
    return out


def discover(base, key, today, log):
    d = today - dt.timedelta(days=1)
    for _ in range(14):
        if d.weekday() != 6:
            log('%s 가락시장 전체 품목에서 쪽파 코드 찾는 중' % d)
            rows = get_all(base, key, {'cond[trd_clcln_ymd::EQ]': d.isoformat(), 'cond[whsl_mrkt_cd::EQ]': '110001'}, 15)
            hit = next((r for r in rows if norm(r.get('gds_mclsf_nm')) == '쪽파'), None) or \
                next((r for r in rows if '쪽파' in norm(r.get('gds_mclsf_nm'))), None)
            if hit:
                return {'lclsf': hit.get('gds_lclsf_cd'), 'mclsf': hit.get('gds_mclsf_cd'),
                        'lname': hit.get('gds_lclsf_nm'), 'mname': hit.get('gds_mclsf_nm')}
        d -= dt.timedelta(days=1)
    raise Fatal('최근 2주 가락시장 자료에서 쪽파를 찾지 못함')


# 정산 API는 시장 코드가 꼭 있어야 쪽파가 나옴(2026-12 진단). 대상 시장만 차례로 부름.
TARGET = ['110001', '110008', '220001', '240001', '240004', '210001', '250001']   # 서울가락·강서, 대구북부, 광주각화·서부, 부산엄궁, 대전오정


def day_q(st, d, mkt=None):
    q = {'cond[trd_clcln_ymd::EQ]': d, 'cond[gds_lclsf_cd::EQ]': st['lclsf'], 'cond[gds_mclsf_cd::EQ]': st['mclsf']}
    if mkt:
        q['cond[whsl_mrkt_cd::EQ]'] = mkt
    return q


def first_year(base, key, st, this_year, log, today=None):
    """자료가 시작되는 해: 해마다 1·3·5·7·9·11월 중순 평일을 찔러 보고, 하나라도 있으면 그해부터."""
    today = today or dt.date.today()
    for y in range(2005, this_year + 1):
        log('%d년 자료 확인' % y)
        for m in (1, 3, 5, 7, 9, 11):
            d = dt.date(y, m, 15)
            while d.weekday() == 6:
                d += dt.timedelta(days=1)
            if d >= today:
                break
            if get_all(base, key, day_q(st, d.isoformat()), 2):
                return y
    return this_year - 1


PK_LO, PK_HI = 500, 50000  # 원/kg. 벗어나면 단위·중량 입력 오류로 보고 버림 (예: 86,400원/kg)

def lot(r):
    """한 행 → (금액, kg). 정산(totprc·unit_tot_qty)과 원천(scsbd_prc×qty, unit_qty×qty) 둘 다 처리. kg 단위만."""
    u = str(r.get('unit_nm') or '').strip().lower()
    if u not in ('kg', 'g', '㎏', '', '.'):
        return None
    try:
        if r.get('totprc') not in (None, ''):
            won, kg = float(r.get('totprc') or 0), float(r.get('unit_tot_qty') or 0)
        else:
            q = float(r.get('qty') or 0)
            won, kg = float(r.get('scsbd_prc') or 0) * q, float(r.get('unit_qty') or 0) * q
    except (TypeError, ValueError):
        return None
    if u == 'g':
        kg /= 1000.0
    if kg <= 0 or won <= 0 or not (PK_LO <= won / kg <= PK_HI):
        return None
    return won, kg


def clean(v):
    v = str(v if v is not None else '').strip()
    return '' if v in ('.', '-') else v


def aggregate(d, rows):
    """하루치 행 → 시장·품종·등급별 합계, 출하지별 합계"""
    out, pl = {}, {}
    for r in rows:
        if '쪽파' not in norm(r.get('gds_mclsf_nm')):
            continue
        x = lot(r)
        if not x:
            continue
        won, kg = x
        var = norm(r.get('gds_sclsf_nm')) or '?'
        k = (str(r.get('whsl_mrkt_cd') or ''), str(r.get('whsl_mrkt_nm') or '').strip(), var, norm(r.get('grd_nm')))
        a = out.setdefault(k, [0.0, 0.0, 0])
        a[0] += won; a[1] += kg; a[2] += 1
        p = clean(r.get('plor_nm'))
        if p:
            b = pl.setdefault((k[0], var, ' '.join(p.split()[:2])), [0.0, 0.0])
            b[0] += won; b[1] += kg
    recs = [{'date': d, 'market_code': k[0], 'market': k[1], 'variety': k[2], 'grade': k[3],
             'total_won': round(v[0]), 'total_kg': round(v[1], 2), 'rows': v[2]} for k, v in sorted(out.items())]
    plor = [{'date': d, 'market_code': k[0], 'variety': k[1], 'plor': k[2], 'total_won': round(v[0]), 'total_kg': round(v[1], 2)}
            for k, v in sorted(pl.items())]
    # 거래가 없던 날도 한 줄 남김(시장 빈칸, 0) → '그날은 비었다'를 알 수 있게
    return (recs or [{'date': d, 'market_code': '', 'market': '', 'variety': '', 'grade': '', 'total_won': 0, 'total_kg': 0, 'rows': 0}]), plor


def read_csv(path):
    by_date = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                by_date.setdefault(r['date'], []).append(r)
    return by_date


def write_csv(path, by_date, since=None, fields=None):
    fields = fields or FIELDS
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:   # BOM: 엑셀에서 한글이 안 깨짐
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for d in sorted(by_date):
            if since and d < since:
                continue
            for r in by_date[d]:
                w.writerow({k: r.get(k, '') for k in fields})
    for i in range(5):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:   # 엑셀 등이 파일을 열고 있을 때
            time.sleep(2)
    print('  !! %s 파일이 다른 프로그램(엑셀 등)에 열려 있어 저장 못 함. 닫고 다시 실행하세요. (받은 내용은 %s 에 있음)' % (path, tmp))
    return False


def save_raw(raw_dir, d, rows):
    """원자료: 하루 한 파일(raw/YYYY-MM/YYYY-MM-DD.csv.gz). 다시 받으면 덮어씀(중복 없음)."""
    folder = os.path.join(raw_dir, d[:7])
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, d + '.csv.gz')
    keys = sorted({k for r in rows for k in r})
    tmp = path + '.tmp'
    with gzip.open(tmp, 'wt', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)


MARKETS32 = {'110001': '서울가락', '110008': '서울강서', '230001': '인천남촌', '230003': '인천삼산', '310101': '수원', '310401': '안양',
             '310901': '안산', '311201': '구리', '250001': '대전오정', '250003': '대전노은', '330101': '청주', '330201': '충주',
             '340101': '천안', '240001': '광주각화', '240004': '광주서부', '350101': '전주', '350301': '익산', '350402': '정읍',
             '360301': '순천', '210001': '부산엄궁', '210009': '부산반여', '220001': '대구북부', '380201': '울산', '370101': '포항',
             '370401': '안동', '371501': '구미', '380101': '창원팔용', '380303': '창원내서', '380401': '진주', '320101': '춘천',
             '320201': '원주', '320301': '강릉'}
APIS = {'정산': 'https://apis.data.go.kr/B552845/katSale/trades',
        '실시간': 'https://apis.data.go.kr/B552845/katRealTime2/trades2',
        '원천': 'https://apis.data.go.kr/B552845/katOrigin/trades'}


def diagnose(base, key):
    out = []

    def say(s=''):
        print(s, flush=True); out.append(s)

    def q(api, d, mkt=None, extra=None):
        p = {'cond[trd_clcln_ymd::EQ]': d}
        if mkt:
            p['cond[whsl_mrkt_cd::EQ]'] = mkt
        p.update(extra or {})
        try:
            items, total = get_page(APIS[api] if base == BASE else base, key, p, 1)
            return total, items, None
        except Exception as e:
            return 0, [], str(e)[:120]

    today = dt.datetime.now(KST).date()
    d1 = today - dt.timedelta(days=1)
    while d1.weekday() >= 5:
        d1 -= dt.timedelta(days=1)
    d1 = d1.isoformat()
    name = {'cond[gds_mclsf_nm::EQ]': '쪽파'}
    say('== 1. API별 · 시장별 쪽파 건수 (%s, 품목 이름 "쪽파"로 거름) ==' % d1)
    sample = {}
    for api in APIS:
        line = []
        for m in ('110001', '220001', '240001', '240004'):
            t, items, err = q(api, d1, m, name)
            line.append('%s:%s' % (MARKETS32[m], err or t))
            if items and api not in sample:
                sample[api] = items
        t, items, err = q(api, d1, None, name)
        line.append('시장없이:%s' % (err or t))
        say('  %-4s %s' % (api, '  '.join(line)))
    say('')
    for api, items in sample.items():
        say('== 2. %s 응답 항목 (예시 1행) ==' % api)
        say('  ' + json.dumps(items[0], ensure_ascii=False))
        kinds = {}
        for r in items:
            k = '%s / %s / 단위 %s %s / 포장 %s / 등급 %s' % (r.get('gds_mclsf_nm'), r.get('gds_sclsf_nm'), r.get('unit_qty'), r.get('unit_nm'), r.get('pkg_nm'), r.get('grd_nm'))
            kinds[k] = kinds.get(k, 0) + 1
        for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:10]:
            say('   %3d행  %s' % (v, k))
        say('')
    say('== 3. 32개 공영도매시장 중 쪽파가 거래된 곳 (%s, 정산) ==' % d1)
    hits = []
    for m, nm in MARKETS32.items():
        t, items, err = q('정산', d1, m, name)
        if t:
            names = sorted({str(r.get('whsl_mrkt_nm')) for r in items})
            hits.append('%s(%s) %d건' % (nm, ','.join(names), t))
    say('  ' + (' · '.join(hits) or '없음'))
    say('')
    say('== 4. 과거 자료가 어디까지 있는지 (서울가락, 쪽파) ==')
    for y in range(2015, today.year + 1):
        d = dt.date(y, 1, 15)
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        res = []
        for api in ('정산', '원천'):
            t, _, err = q(api, d.isoformat(), '110001', name)
            res.append('%s:%s' % (api, err or t))
        say('  %s  %s' % (d.isoformat(), '  '.join(res)))
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'diagnose.txt')
    open(path, 'w', encoding='utf-8-sig').write('\n'.join(out) + '\n')
    say('')
    say('결과를 %s 에 저장했습니다.' % path)


def main():
    ap = argparse.ArgumentParser(description='쪽파 도매시장 경매(정산·원천) 자료 수집')
    ap.add_argument('--key', default=os.environ.get('DATA_GO_KR_KEY', ''))
    ap.add_argument('--out', default='data')
    ap.add_argument('--start', help='시작 날짜 YYYY-MM-DD (기본: 자료가 있는 첫해)')
    ap.add_argument('--refetch-days', type=int, default=7, help='정산이 늦게 올라오는 것 대비, 최근 며칠은 다시 받음')
    ap.add_argument('--recent-days', type=int, default=45)
    ap.add_argument('--threads', type=int, default=5)
    ap.add_argument('--max-calls', type=int, default=9000, help='한 번 실행에 받을 최대 날짜 수 (하루 호출 한도 보호)')
    ap.add_argument('--check', action='store_true', help='인증키만 빠르게 점검하고 끝냄')
    ap.add_argument('--diagnose', action='store_true', help='API 동작 진단(조회 방식·자료 시작 연도·깐쪽파 이름) 후 diagnose.txt 저장')
    ap.add_argument('--rps', type=float, default=4, help='초당 최대 호출 수')
    ap.add_argument('--raw', action='store_true', help='원자료(쪽파 모든 행)도 raw/ 에 보관')
    ap.add_argument('--api', choices=['settle', 'origin'], default='settle', help='settle=정산(2018~), origin=원천(2015~, 출하지)')
    ap.add_argument('--base-url', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--today', help=argparse.SUPPRESS)
    a = ap.parse_args()
    kf = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'key.txt')
    key_from = '--key 또는 run_collect.bat'
    if os.path.exists(kf):   # key.txt 가 있으면 그것을 우선(bat 파일은 % 를 망가뜨릴 수 있음)
        k = open(kf, encoding='utf-8-sig').readline().strip()
        if k and 'PUT_YOUR_KEY' not in k:
            a.key, key_from = k, 'key.txt'
    if not a.key or 'PUT_YOUR_KEY' in a.key or '여기에' in a.key:
        sys.exit('인증키가 없습니다. run_collect.bat 위쪽 인증키 칸(@set "DATA_GO_KR_KEY=...")의 PUT_YOUR_KEY_HERE 를 내 인증키로 바꾸세요.')

    def log(s):
        print(time.strftime('%H:%M:%S'), s, flush=True)

    C = API_CONF[a.api]
    a.base_url = a.base_url or C['base']
    RATE.rps = a.rps
    if a.diagnose:
        diagnose(a.base_url, a.key)
        return
    if a.check:
        raw = a.key.strip()
        dec = urllib.parse.unquote(raw) if '%' in raw else raw
        print('  받은 인증키(%s): %s…%s  길이 %d자, %s' % (key_from, raw[:4], raw[-4:], len(raw),
              'Encoding 키(% 포함)' if '%' in raw else 'Decoding 키'))
        print('  풀어 쓴 키: %s…%s  길이 %d자 · 공백 %s · + / = 개수 %d/%d/%d' % (dec[:4], dec[-4:], len(dec),
              '있음(!)' if any(c.isspace() for c in dec) else '없음', dec.count('+'), dec.count('/'), dec.count('=')))
        print('  → 공공데이터포털 마이페이지의 일반 인증키(Decoding)와 앞 4자·끝 4자·길이가 같은지 비교하세요.')
        dd = dt.datetime.now(KST).date() - dt.timedelta(days=2)
        while dd.weekday() >= 5:
            dd -= dt.timedelta(days=1)
        d = dd.isoformat()
        try:
            items, total = get_page(a.base_url, a.key, {'cond[trd_clcln_ymd::EQ]': d, 'cond[whsl_mrkt_cd::EQ]': '110001'}, 1)
            print('인증키 정상: %s 가락시장 자료 %d행' % (d, total))
        except Fatal as e:
            print('인증키 점검 실패:\n' + str(e)); sys.exit(2)
        return

    os.makedirs(a.out, exist_ok=True)
    st_path = os.path.join(a.out, C['state'])
    daily_path = os.path.join(a.out, C['prefix'] + '_daily.csv')
    plor_path = os.path.join(a.out, C['prefix'] + '_plor.csv')
    st = json.load(open(st_path, encoding='utf-8')) if os.path.exists(st_path) else {}
    by_date = read_csv(daily_path)
    by_plor = read_csv(plor_path)
    # '받은 날' = 기록 ∩ CSV에 실제로 있는 날(빈 날도 표시 줄로 들어 있음). CSV 저장이 실패했던 날은 다시 받음.
    if st.get('query') != 'by-market-v2':
        for pth in (daily_path, plor_path):   # 예전 형식 파일은 지우지 않고 .bak 으로 남김
            if os.path.exists(pth) and os.path.getsize(pth) > 200 and not os.path.exists(pth + '.v1.bak'):
                os.replace(pth, pth + '.v1.bak')
        st['fetched'] = []; by_date = {}; by_plor = {}; st['query'] = 'by-market-v2'   # 예전 형식(등급·출하지 없음)은 버리고 다시
    done = set(st.get('fetched', [])) & set(by_date)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(KST).date()

    changed = [False]

    def save_state():
        st['fetched'] = sorted(done)
        if changed[0]:   # 자료가 바뀐 때만 시각 갱신(GitHub에 빈 커밋이 안 생기게)
            st['updated'] = dt.datetime.now(KST).isoformat(timespec='seconds')
        tmp = st_path + '.tmp'
        json.dump(st, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, st_path)

    if not st.get('mclsf') and a.api == 'origin':   # 품목 코드는 정산 쪽에서 찾아 둔 것을 씀
        sp = os.path.join(a.out, API_CONF['settle']['state'])
        try:
            s0 = json.load(open(sp, encoding='utf-8')) if os.path.exists(sp) else {}
        except ValueError:
            s0 = {}
        if s0.get('mclsf'):
            st.update({k: s0[k] for k in ('lclsf', 'mclsf', 'lname', 'mname') if k in s0})
    if not st.get('mclsf'):
        st.update(discover(BASE if a.base_url == ORIGIN else a.base_url, a.key, today, log))   # 품목 코드는 정산에서 찾음(원천은 최근이 비어 있음)
        log('쪽파 코드: %s/%s (%s > %s)' % (st['lclsf'], st['mclsf'], st.get('lname'), st.get('mname')))
    if a.start:
        st['start'] = a.start
    if not st.get('start') or st['start'] > C['start']:
        st['start'] = C['start']   # 진단: 정산 2018년~, 원천 2015년~ (시장 코드로 조회 시)
    save_state()

    start = dt.date.fromisoformat(st['start'])
    redo_from = today - dt.timedelta(days=a.refetch_days)
    recheck_from = today - dt.timedelta(days=30)   # 최근 30일 안의 '빈 평일'은 다시 확인(점검 중 빈 응답 대비)
    todo, d = [], start
    while d < today:
        s = d.isoformat()
        empty = s in by_date and all(not r['market'] for r in by_date[s])
        if s not in done or d >= redo_from or (d >= recheck_from and empty and d.weekday() != 6):
            todo.append(s)
        d += dt.timedelta(days=1)
    todo.sort(reverse=True)  # 최근 것부터
    max_days = max(1, a.max_calls // len(TARGET))
    if len(todo) > max_days:
        log('받을 날이 %d일(하루 %d번 호출)이라 이번엔 최근 %d일만 받습니다. 내일 다시 실행하면 이어서 받습니다.' % (len(todo), len(TARGET), max_days))
        todo = todo[:max_days]
    log('받을 날짜 %d일 (%s ~ %s)' % (len(todo), todo[-1] if todo else '-', todo[0] if todo else '-'))

    lock = threading.Lock()
    n_ok = n_fail = 0
    fatal = None

    def work(day):
        rows = []
        for m in TARGET:
            rows += get_all(a.base_url, a.key, day_q(st, day, m))
        if a.raw:
            save_raw(os.path.join(a.out, C['raw']), day, rows)
        return day, aggregate(day, rows)

    ex = ThreadPoolExecutor(max_workers=a.threads)
    futs = {ex.submit(work, x): x for x in todo}
    try:
        for i, f in enumerate(as_completed(futs), 1):
            day = futs[f]
            try:
                day, (recs, plor) = f.result()
                with lock:
                    old = by_date.get(day)
                    by_date[day] = recs
                    if plor:
                        by_plor[day] = plor
                    else:
                        by_plor.pop(day, None)
                    sig = lambda rs: [(r['market'], r['variety'], r.get('grade', ''), str(r['total_won']), str(r['total_kg'])) for r in rs]
                    if old is None or sig(old) != sig(recs):
                        changed[0] = True
                    done.add(day)
                n_ok += 1
            except Fatal as e:
                fatal = e
                break
            except Exception as e:
                n_fail += 1
                log('%s 실패(다음 실행 때 다시): %s' % (day, e))
            if i % 100 == 0:
                log('%d / %d' % (i, len(todo)))
                if write_csv(plor_path, by_plor, fields=PFIELDS) and write_csv(daily_path, by_date):
                    save_state()
    except KeyboardInterrupt:
        log('중지 요청(Ctrl+C). 받은 데까지 저장합니다.')
        fatal = Fatal('사용자가 중지함')
    finally:
        STOP.set()
        for g in futs:
            g.cancel()            # 남은 날은 호출하지 않음
        ex.shutdown(wait=True)

    ok1 = write_csv(plor_path, by_plor, fields=PFIELDS) and write_csv(daily_path, by_date)
    since = (today - dt.timedelta(days=a.recent_days)).isoformat()
    ok2 = write_csv(os.path.join(a.out, C['prefix'] + '_recent.csv'), by_date, since=since)
    if ok1:
        save_state()        # 출하지·일별 파일이 둘 다 저장됐을 때만 '받은 날'로 기록
    if not (ok1 and ok2):
        log('CSV 저장 실패 — 파일을 닫고 다시 실행하면 빠진 날을 다시 받습니다.')
        sys.exit(4)
    ggan = sum(1 for d in by_date if any('깐' in r['variety'] for r in by_date[d]))
    vt = {}
    for d in by_date:
        for r in by_date[d]:
            if r['variety']:
                vt[r['variety']] = vt.get(r['variety'], 0) + 1
    log('쪽파 소분류(품종) 이름: ' + ', '.join('%s %d' % kv for kv in sorted(vt.items(), key=lambda x: -x[1])[:8]))
    log('완료: 성공 %d일, 실패 %d일 · 깐쪽파 거래가 있는 날 %d일 · 파일 %s' % (n_ok, n_fail, ggan, daily_path))
    if fatal:
        log('중단: %s' % fatal)
        sys.exit(2)


if __name__ == '__main__':
    try:
        main()
    except Fatal as e:
        print('\n[중단] ' + str(e)); sys.exit(2)
    except KeyboardInterrupt:
        print('\n[중단] 사용자가 멈춤. 다시 실행하면 이어서 받습니다.'); sys.exit(2)
    except RuntimeError as e:
        print('\n[중단] ' + str(e) + '\n  → 인터넷 연결을 확인하고 다시 실행하세요. 받은 데까지는 저장되어 이어서 받습니다.'); sys.exit(3)
