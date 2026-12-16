#!/usr/bin/env python3
"""PC에서 예측 엔진을 돌려 앱이 볼 결과(results.json)와 점검 보고서(report.txt)를 만듦.

기준 가격 = 경매 경락가(깐쪽파, kg당, 모든 등급 kg 가중 평균)
  - data/jjokpa_daily.csv : 정산 API (2018~)          ← 같은 날·시장에 둘 다 있으면 정산 우선
  - data/origin_daily.csv : 원천 API (2015~, 낙찰 건별)
  - data/kamis_daily.csv  : KAMIS 도매가(중도매인 판매가). 경락가가 없는 옛날(2000~2014)을
                            '닮은 해 후보'로만 쓰려고 경락가 수준으로 비율 맞춰 이어 붙임. 정확도 채점은 경락가 구간만.
  경락가가 2년치 미만인 시장은 KAMIS로 임시 계산하고 '임시'라고 표시.
"""
import csv, datetime as dt, json, math, os, statistics, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
import weather_model as WM
import review as RV
import nowcast as NC

HERE = os.path.dirname(os.path.abspath(__file__))
KST = dt.timezone(dt.timedelta(hours=9))
# (id, 이름, 시장 코드들(None=수집한 시장 전부), 이어 붙일 KAMIS 지역)
SERIES = [
    ('all', '전국', None, '전국평균'),
    ('garak', '서울가락', ['110001'], '서울'),
    ('dgbukbu', '대구북부', ['220001'], '대구'),
    ('gjgakhwa', '광주각화', ['240001'], '광주'),
    ('gjseobu', '광주서부', ['240004'], '광주'),
    ('gangseo', '서울강서', ['110008'], '서울'),
    ('busan', '부산엄궁', ['210001'], '부산'),
    ('daejeon', '대전오정', ['250001'], '대전'),
]
MIN_AUCTION_DAYS = 400     # 경락가가 이보다 적으면(약 1.5년) KAMIS 임시
VARIETY = '깐'             # 소분류 이름에 '깐'이 들어간 것 = 깐쪽파


def nz(x, nd=4):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(x, nd) if isinstance(x, float) else x


def rows_of(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def load_kamis(path):
    by = {}
    for r in rows_of(path):
        try:
            p = float(r['price_per_kg'])
        except (TypeError, ValueError):
            continue
        if p > 0:
            by.setdefault((r['region'], r['grade']), []).append({'d': r['date'], 'tp': p, 'kg': 1.0})
    for k in by:
        by[k].sort(key=lambda x: x['d'])
    return by


def load_auction(data):
    """→ ({시장코드: {날짜: [금액, kg]}}, {(날짜, 등급): kg}, 출처 요약)"""
    srcs = {}
    grade = {}
    for name, fn in (('정산', 'jjokpa_daily.csv'), ('원천', 'origin_daily.csv')):
        m = {}
        for r in rows_of(os.path.join(data, fn)):
            if VARIETY not in (r.get('variety') or '') or not r.get('market_code'):
                continue
            try:
                w, k = float(r['total_won']), float(r['total_kg'])
            except (TypeError, ValueError):
                continue
            if w > 0 and k > 0:
                a = m.setdefault(r['market_code'], {}).setdefault(r['date'], [0.0, 0.0])
                a[0] += w; a[1] += k
        srcs[name] = m
    merged = {}
    for name in ('원천', '정산'):          # 정산이 나중에 덮어씀 = 정산 우선
        for code, days in srcs[name].items():
            merged.setdefault(code, {}).update(days)
    # 등급별 kg (하품 비중 보기용) — 같은 날·시장은 정산 우선
    gsrc = {}
    for name, fn in (('원천', 'origin_daily.csv'), ('정산', 'jjokpa_daily.csv')):
        g = {}
        for r in rows_of(os.path.join(data, fn)):
            if VARIETY not in (r.get('variety') or '') or not r.get('market_code'):
                continue
            try:
                k = float(r['total_kg'])
            except (TypeError, ValueError):
                continue
            d = g.setdefault((r['date'], r['market_code']), {})
            d[r.get('grade') or '?'] = d.get(r.get('grade') or '?', 0) + k
        gsrc.update(g)
    for (d, c), gs in gsrc.items():
        for gname, k in gs.items():
            grade[(d, gname, c)] = k
    info = {}
    for name, m in srcs.items():
        ds = sorted({d for days in m.values() for d in days})
        info[name] = {'from': ds[0] if ds else None, 'to': ds[-1] if ds else None, 'days': len(ds), 'markets': len(m)}
    # 정산·원천이 둘 다 있는 날의 가격 차이(같은 경매인지 확인)
    diffs = []
    for code in srcs['정산']:
        for d, (w1, k1) in srcs['정산'][code].items():
            o = srcs['원천'].get(code, {}).get(d)
            if o and o[1] > 0:
                diffs.append((w1 / k1) / (o[0] / o[1]) - 1)
    info['정산vs원천'] = {'n': len(diffs), 'median': nz(statistics.median(diffs)) if diffs else None,
                       'p90abs': nz(sorted(abs(x) for x in diffs)[int(0.9 * (len(diffs) - 1))]) if diffs else None}
    return merged, grade, info


def weekly_map(daily):
    W = E.build_weekly(daily)
    return {E.date_str(E.week_start(W.w0 + i)): math.exp(W.nominal[i]) for i in range(W.n) if not E.isnan(W.nominal[i])} if W else {}


def splice(auction_daily, kamis_daily):
    """경락가 앞의 빈 기간을 KAMIS×비율로 채움. 비율 = 겹치는 주의 (경락가/KAMIS) 중앙값."""
    if not kamis_daily or not auction_daily:
        return auction_daily, None
    a, k = weekly_map(auction_daily), weekly_map(kamis_daily)
    both = sorted(set(a) & set(k))
    if len(both) < 26:
        return auction_daily, {'overlapWeeks': len(both), 'used': False}
    rs = [a[w] / k[w] for w in both]
    ratio = statistics.median(rs)
    by_year = {}
    for w, r in zip(both, rs):
        by_year.setdefault(w[:4], []).append(r)
    yr = {y: round(statistics.median(v), 3) for y, v in sorted(by_year.items()) if len(v) >= 10}
    vals = list(yr.values())
    cv = statistics.pstdev(vals) / statistics.mean(vals) if len(vals) >= 2 else None
    first = auction_daily[0]['d']
    # KAMIS 구간은 거래량이 없으므로 경락가 하루 거래량 중앙값을 넣음 → 경락가 초반 주의 '거래량 너무 적은 주' 거르기가 제대로 작동
    kg_med = statistics.median(r['kg'] for r in auction_daily)
    add = [{'d': r['d'], 'tp': r['tp'] * ratio * kg_med, 'kg': kg_med} for r in kamis_daily if r['d'] < first]
    return add + auction_daily, {'overlapWeeks': len(both), 'ratio': round(ratio, 3), 'byYear': yr, 'cv': nz(cv), 'used': True,
                                 'from': add[0]['d'] if add else None}


def desc(p):
    if p['gamma'] >= 1:
        return '예년 평균 흐름' + (' ×%s' % p['beta'] if p['beta'] < 1 else '')
    return '닮은 해 %d개(최근 %d주 비교, ±%d주)%s%s' % (p['K'], p['L'], p['S'], ' + 예년평균 반' if p['gamma'] else '',
                                                 ' ×%s' % p['beta'] if p['beta'] < 1 else '')


def summarize(o):
    r = {str(h): {'mape': nz(o[h]['mape']), 'n': o[h]['n'], 'dir': nz(o[h]['dir'])} for h in E.EVAL_H}
    r['avg'] = nz(o['avg'])
    return r


def p_up(errs, h, gap):
    """과거 채점 오차(예측-실제, 로그)로 본 '실제가 지금 값보다 높을' 확률. gap = log(예측/지금). 사이 거리는 앞뒤 보간."""
    def frac(hh):
        e = errs.get(hh) or []
        return sum(x < gap for x in e) / len(e) if len(e) >= 30 else None
    lows = [x for x in E.EVAL_H if x <= h]
    lo = lows[-1] if lows else E.EVAL_H[0]
    hi = next((x for x in E.EVAL_H if x >= h), E.EVAL_H[-1])
    a, b = frac(lo), frac(hi)
    if a is None or b is None:
        return None
    f = 0 if hi == lo else (h - lo) / (hi - lo)
    return round(a + f * (b - a), 3)


def avg_same_period(W, i, years=5):
    """i번째 주와 같은 시기(1~5년 전 같은 주, 앞뒤 1주 평균) 실제 경락가(원화 그대로)의 평균. 3년 이상 있을 때만."""
    vals = []
    for k in range(1, years + 1):
        js = [i - 52 * k + d for d in (-1, 0, 1)]
        v = [math.exp(W.nominal[j]) for j in js if 0 <= j < W.n and not E.isnan(W.nominal[j])]
        if v:
            vals.append(sum(v) / len(v))
    return round(sum(vals) / len(vals)) if len(vals) >= 3 else None


def run_series(daily, last_day, log_cpi, eval_from_day=None, wx=None):
    W = E.build_weekly(daily, log_cpi, last_day)
    ev = 0
    if eval_from_day:
        ev = max(0, E.week_of(E.day_num(eval_from_day)) - W.w0 + 1)   # 경락가 첫 주 다음 주부터 채점
    wf = E.walk_forward(W, eval_from=ev)
    fc = E.forecast_now(W, wf['finalParams'], wf['band'])
    t_end = fc['t'] if fc else W.n - 1
    hist, avg5 = [], []
    for i in range(max(0, t_end - 103), W.n):
        v = W.nominal[i]
        hist.append([E.date_str(E.week_start(W.w0 + i)), None if E.isnan(v) else round(math.exp(v))])
        avg5.append([E.date_str(E.week_start(W.w0 + i)), avg_same_period(W, i)])
    analogs, cur = [], []
    if fc:
        for a in fc['analogs']:
            path = []
            for k in range(-26, 13):
                i = a['c'] + k
                if 0 <= i < W.n and not E.isnan(W.lp[i]) and not E.isnan(W.lp[a['c']]):
                    path.append([k, round(fc['anchor'] * math.exp(W.lp[i] - W.lp[a['c']]))])
            analogs.append({'year': a['year'], 'shift': a['shift'], 'path': path})
        for k in range(-26, 1):
            i = fc['t'] + k
            if 0 <= i and not E.isnan(W.lp[i]):
                cur.append([k, round(fc['anchor'] * math.exp(W.lp[i] - W.lp[fc['t']]))])
    errs = wf.get('errs') or {}
    pts = []
    off = 0   # 날씨 검증은 날씨 기준일이 든 주부터 h주 뒤를 잼 → 예측 기준 주와의 차이만큼 당겨서 씀
    if fc and wx and wx.get('asof'):
        a = dt.date.fromisoformat(wx['asof']); a -= dt.timedelta(days=a.weekday())
        off = max(0, (a - dt.date.fromisoformat(fc['anchorDate'])).days // 7)
    for p in (fc['pts'] if fc else []):
        s = math.exp(WM.shift_at(wx, max(0, p['h'] - off))) if wx else 1.0
        pts.append({'h': p['h'], 'week': p['date'], 'p': round(p['p'] * s), 'lo': round(p['lo'] * s) if p['lo'] else None,
                    'hi': round(p['hi'] * s) if p['hi'] else None, 'pPrice': round(p['p']),
                    'up': p_up(errs, p['h'], math.log(p['p'] * s / fc['anchor'])) if fc['anchor'] else None,
                    'avg5': avg_same_period(W, fc['t'] + p['h'])})
    return {
        'last': {'week': E.date_str(E.week_start(W.w0 + t_end)), 'price': round(fc['anchor']) if fc else None, 'stale': bool(fc and fc['stale'])},
        'partial': {'from': W.partial['from'], 'to': W.partial['to'], 'price': round(W.partial['tp'] / W.partial['kg'])} if W.partial and W.partial['kg'] else None,
        'history': hist, 'avg5': avg5, 'forecast': pts, 'analogs': analogs, 'current': cur,
        'accuracy': {k: summarize(v) for k, v in wf['overall'].items()},
        'perYear': [{'year': y['year'], 'tuned': nz(y['tuned']['avg']), 'def': nz(y['def']['avg']), 'clim': nz(y['clim']['avg']), 'naive': nz(y['naive']['avg'])} for y in wf['perYear']],
        'method': {str(h): desc(wf['finalParams'][h]) for h in E.EVAL_H},
        'testYears': wf['testYears'], 'insufficient': wf['insufficient'],
        'from': daily[0]['d'], 'to': daily[-1]['d'], 'days': len(daily),
    }


def grade_table(grade):
    """겨울(10~3월) 시즌별 등급 kg 비중"""
    by = {}
    for (d, g, _), kg in grade.items():
        m = int(d[5:7])
        if m not in (10, 11, 12, 1, 2, 3):
            continue
        season = int(d[:4]) if m >= 10 else int(d[:4]) - 1
        a = by.setdefault(season, {})
        a[g] = a.get(g, 0) + kg
    out = {}
    for s, gs in sorted(by.items()):
        t = sum(gs.values())
        if t > 0:
            out[str(s)] = {g: round(v / t, 3) for g, v in sorted(gs.items(), key=lambda x: -x[1])}
    return out


def main():
    data = os.path.join(HERE, 'data')
    today = dt.datetime.now(KST).date()
    kam = load_kamis(os.path.join(data, 'kamis_daily.csv'))
    auc, grade, ainfo = load_auction(data)
    # 출하지: 같은 날·시장은 정산 우선(둘 다 있으면 두 번 세지 않음)
    ps = rows_of(os.path.join(data, 'jjokpa_plor.csv'))
    seen = {(r['date'], r['market_code']) for r in ps}
    plor = ps + [r for r in rows_of(os.path.join(data, 'origin_plor.csv')) if (r['date'], r['market_code']) not in seen]
    if not kam and not auc:
        sys.exit('자료가 없습니다. run_all.bat 의 수집 단계가 먼저 돌아야 합니다.')
    log_cpi = E.make_deflator(E.CPI_DEFAULT)
    days_all = [d for m in auc.values() for d in m] + [r['d'] for v in kam.values() for r in v]
    last_day = max(days_all)
    out = {'generated': dt.datetime.now(KST).isoformat(timespec='minutes'), 'lastData': last_day,
           'note': '경매 경락가(깐쪽파, kg당, 전 등급 평균) 기준. 물가 보정 후 비교, 예측은 원화(물가 반영)로 표시.',
           'auctionInfo': ainfo, 'markets': []}

    # 시장별 일별 경락가
    def auction_daily(codes):
        codes = codes or list(auc)
        acc = {}
        for c in codes:
            for d, (w, k) in auc.get(c, {}).items():
                a = acc.setdefault(d, [0.0, 0.0]); a[0] += w; a[1] += k
        return [{'d': d, 'tp': v[0], 'kg': v[1]} for d, v in sorted(acc.items())]

    # 날씨: 전국 경락가(이어 붙인 것) 주간값으로 검증
    nat = auction_daily(None)
    nat_full, _ = splice(nat, kam.get(('전국평균', '상품'))) if len(nat) >= MIN_AUCTION_DAYS else (kam.get(('전국평균', '상품')) or [], None)
    wx = None
    try:
        wx = WM.run(os.path.join(data, 'weather_daily.csv'), plor, weekly_map(nat_full) if nat_full else {}, today)
        wx['priceBasis'] = '경락가' if len(nat) >= MIN_AUCTION_DAYS else 'KAMIS(임시)'
        wx['grades'] = grade_table(grade)
        try:
            import lowgrade
            wx['lowShare'] = lowgrade.compute(data)
        except Exception as e:
            wx['lowShare'] = {'error': str(e)}
    except Exception as e:
        wx = {'ok': False, 'why': '날씨 계산 실패: %s' % e}
    out['weather'] = wx
    print('날씨 검증: %s' % (('반영함' if wx.get('used') else '반영 안 함(검증 통과 못 함)') if wx.get('ok') else wx.get('why')))

    for sid, label, codes, kregion in SERIES:
        ad = auction_daily(codes)
        kd = kam.get((kregion, '상품'))
        if len(ad) >= MIN_AUCTION_DAYS:
            daily, sp = splice(ad, kd)
            basis, ev_day = '경락가', ad[0]['d']
            src = '경매 경락가 %s~' % ad[0]['d'][:7] + (' · 그 이전은 KAMIS×%.2f로 이어 붙임(후보용)' % sp['ratio'] if sp and sp.get('used') else '')
        elif kd and len(kd) >= 300:
            daily, sp, basis, ev_day = kd, None, 'KAMIS(임시)', None
            src = 'KAMIS 도매가(임시: 경락가 %d일뿐, %d일 넘으면 자동 전환)' % (len(ad), MIN_AUCTION_DAYS)
        else:
            print('%s: 자료 부족 — 건너뜀 (경락가 %d일)' % (label, len(ad)))
            continue
        t0 = time.time()
        try:
            r = run_series(daily, last_day, log_cpi, ev_day, wx if wx and wx.get('ok') else None)
        except Exception as e:
            print('%s: 계산 실패 %s' % (label, e)); continue
        r.update({'id': sid, 'label': label, 'grade': '깐쪽파', 'basis': basis, 'source': src, 'splice': sp, 'codes': codes or sorted(auc),
                  'auctionDays': len(ad)})
        # 출발점을 최근 5거래일로(검증해서 고른 만큼만)
        try:
            if basis == '경락가':
                al, asc = NC.choose_alpha(ad, ad[0]['d'])
                r['nowcast'] = NC.apply(r, ad, al) or {}
                r['nowcast']['test'] = asc
        except Exception as e:
            r['nowcast'] = {'error': str(e)}
        out['markets'].append(r)
        acc = r['accuracy']
        print('%-5s [%s] %s~%s  평균오차 엔진 %s / 그대로 %s / 예년평균 %s  (%.0f초)' % (
            label, basis, r['testYears'][0] if r['testYears'] else '-', r['testYears'][-1] if r['testYears'] else '-',
            pct(acc['tuned']['avg']), pct(acc['naive']['avg']), pct(acc['clim']['avg']), time.time() - t0))
    try:
        out['track'] = NC.log_and_score(os.path.join(data, 'forecast_log.csv'), out, today)
    except Exception as e:
        out['track'] = {'error': str(e)}
    out['review'] = RV.review(out, data, today)
    path = os.path.join(data, 'results.json')
    tmp = path + '.tmp'
    json.dump(out, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)
    rp = os.path.join(data, 'report.txt')
    open(rp, 'w', encoding='utf-8-sig').write(RV.report_text(out))
    print('완료: %s (%d개 시장, %.0fKB) · 점검 보고서 %s' % (path, len(out['markets']), os.path.getsize(path) / 1024, rp))


def pct(v):
    return '-' if v is None else '%.1f%%' % (v * 100)


if __name__ == '__main__':
    main()
