# -*- coding: utf-8 -*-
"""폰이 공공데이터포털에 직접 못 붙을 때를 위한 우회 자료.
최근 거래일(일요일 제외) 11일치 전국 쪽파 경매 건을 data/live/YYYY-MM-DD.json 으로 저장.
오늘·어제·그제만 매번 다시 받고, 그 전 날은 파일이 있으면 그대로 둠.
인증키: 환경변수 DATA_GO_KR_KEY 또는 collector/key.txt (출력에 키를 찍지 않음)
사용: python live_export.py <출력폴더>
"""
import datetime as dt, json, os, sys, time, urllib.parse, urllib.request

RT = 'https://apis.data.go.kr/B552845/katRealTime2/trades2'
OR = 'https://apis.data.go.kr/B552845/katOrigin/trades'
MK = ['110001', '110008', '230001', '230003', '310101', '310401', '310901', '311201', '320101', '320201', '320301',
      '250001', '250003', '330101', '330201', '340101', '240001', '240004', '350101', '350301', '350402', '360301',
      '220001', '370101', '370401', '371501', '210001', '210009', '380201', '380101', '380303', '380401']
F = ['scsbd_dt', 'whsl_mrkt_cd', 'whsl_mrkt_nm', 'corp_nm', 'gds_mclsf_nm', 'gds_sclsf_nm', 'unit_qty', 'unit_nm',
     'pkg_nm', 'grd_nm', 'plor_nm', 'qty', 'scsbd_prc']


def key():
    k = os.environ.get('DATA_GO_KR_KEY', '').strip()
    kf = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'key.txt')
    if os.path.exists(kf):
        k = open(kf, encoding='utf-8-sig').read().strip().splitlines()[0].strip() or k
    if not k:
        sys.exit('인증키 없음')
    return k


def get_all(base, q, k):
    out = []
    for page in range(1, 20):
        qs = dict(q, pageNo=page, numOfRows=1000, returnType='json')
        ek = k if '%' in k else urllib.parse.quote(k, safe='')
        u = base + '?serviceKey=' + ek + '&' + urllib.parse.urlencode(qs)
        for tr in range(3):
            try:
                with urllib.request.urlopen(u, timeout=60) as r:
                    o = json.loads(r.read().decode('utf-8'))
                break
            except Exception as e:
                if tr == 2:
                    raise RuntimeError(type(e).__name__)   # 메시지에 주소(키)가 섞이지 않게 이름만
                time.sleep(3 * (tr + 1))
        h = o.get('response', {}).get('header', {})
        c = str(h.get('resultCode', '0'))
        if c == '03':
            return out
        if c not in ('0', '00', '000'):
            raise RuntimeError('API 오류 %s %s' % (c, h.get('resultMsg', '')))
        b = o['response'].get('body', {})
        it = (b.get('items') or {})
        it = it.get('item', []) if isinstance(it, dict) else it
        if isinstance(it, dict):
            it = [it]
        out += it or []
        if not it or page * 1000 >= int(b.get('totalCount') or 0):
            break
    return out


def fetch_day(d, k):
    q = {'cond[trd_clcln_ymd::EQ]': d, 'cond[gds_mclsf_nm::EQ]': '쪽파'}
    for base in (RT, OR):          # 전국 한 번에
        try:
            rows = get_all(base, q, k)
            if rows:
                return rows
        except Exception as e:
            print('  %s %s 전국: %s' % (d, 'RT' if base == RT else 'OR', e))
    rows = []                      # 안 되면 시장별로
    for m in MK:
        for base in (OR, RT):
            try:
                r = get_all(base, dict(q, **{'cond[whsl_mrkt_cd::EQ]': m}), k)
                if r:
                    rows += r
                    break
            except Exception:
                pass
    return rows


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'live'
    os.makedirs(out, exist_ok=True)
    k = key()
    today = (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()
    days, d = [], today
    while len(days) < 11:
        if d.weekday() != 6:
            days.append(d.isoformat())
        d -= dt.timedelta(days=1)
    fresh = {(today - dt.timedelta(days=i)).isoformat() for i in range(3)}
    for d in days:
        p = os.path.join(out, d + '.json')
        if os.path.exists(p) and d not in fresh:
            continue
        try:
            rows = fetch_day(d, k)
        except Exception as e:
            print('  %s 실패: %s' % (d, e)); continue
        data = {'d': d, 't': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%dT%H:%M'), 'f': F,
                'rows': [[str(r.get(c, '') if r.get(c) is not None else '') for c in F] for r in rows]}
        with open(p, 'w', encoding='utf-8') as fo:
            json.dump(data, fo, ensure_ascii=False, separators=(',', ':'))
        print('  %s: %d건' % (d, len(rows)))
    keep = set(days)                # 11거래일보다 오래된 파일은 지움
    for f in os.listdir(out):
        if f.endswith('.json') and f[:-5] not in keep:
            os.remove(os.path.join(out, f))
    with open(os.path.join(out, 'index.json'), 'w', encoding='utf-8') as fo:
        json.dump({'days': sorted(days), 't': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%dT%H:%M')}, fo)


if __name__ == '__main__':
    main()
