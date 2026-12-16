"""매일 움직이는 출발점 + 매일 예측 기록.

1) 출발점: 엔진은 '마지막으로 찬 주' 평균에서 출발. 그 뒤 며칠치 경락가가 더 있으면
   최근 5거래일 평균으로 출발점을 옮김: 예측 × (최근5일/기준주)^α.
   α(0, 0.5, 1)는 과거 경락가로 검증해 고름: 매주 수요일 시점에서 '기준 주 평균'과 '최근 5거래일 평균' 중
   어느 쪽이 1~12주 뒤 실제 주 평균에 더 가까웠는지(로그 오차 평균). 미래는 안 봄.
2) 기록: 매일 낸 예측을 data/forecast_log.csv 에 쌓고, 실제가 나온 주는 채점해서 '운영 성적'으로 보여 줌.
"""
import csv, datetime as dt, math, os

ALPHAS = (0.0, 0.5, 1.0)
HS = (1, 2, 4, 8, 12)


def _d(s):
    return dt.date.fromisoformat(s)


def _monday(d):
    return d - dt.timedelta(days=d.weekday())


def daily_price(daily):
    """[{'d','tp','kg'}] → {날짜: (금액, kg)}"""
    m = {}
    for r in daily:
        if r['kg'] > 0 and r['tp'] > 0:
            a = m.setdefault(r['d'], [0.0, 0.0]); a[0] += r['tp']; a[1] += r['kg']
    return m


def last_n(dp, upto, n=5):
    ds = sorted(d for d in dp if d <= upto)[-n:]
    w = sum(dp[d][0] for d in ds); k = sum(dp[d][1] for d in ds)
    return (w / k if k else None), ds


def week_avg(dp, mon):
    w = k = 0.0
    for i in range(7):
        x = (mon + dt.timedelta(days=i)).isoformat()
        if x in dp:
            w += dp[x][0]; k += dp[x][1]
    return w / k if k else None


def choose_alpha(daily, from_day):
    """경락가 구간에서 매주 수요일 시점 검증 → α별 평균 로그 오차"""
    dp = daily_price(daily)
    if not dp:
        return 0.0, {}
    days = sorted(dp)
    start = max(_d(from_day), _d(days[0])) + dt.timedelta(days=14)
    end = _d(days[-1]) - dt.timedelta(days=7 * 13)
    err = {a: [] for a in ALPHAS}
    t = start + dt.timedelta(days=(2 - start.weekday()) % 7)   # 수요일
    while t <= end:
        anchor = week_avg(dp, _monday(t) - dt.timedelta(days=7))   # 지난주(찬 주)
        now5, ds = last_n(dp, t.isoformat())
        if anchor and now5 and len(ds) == 5:
            for h in HS:
                act = week_avg(dp, _monday(t) + dt.timedelta(days=7 * h))
                if act:
                    for a in ALPHAS:
                        err[a].append(abs(math.log(act / (anchor * (now5 / anchor) ** a))))
        t += dt.timedelta(days=7)
    score = {a: (sum(v) / len(v) if len(v) >= 100 else None) for a, v in err.items()}
    ok = {a: s for a, s in score.items() if s is not None}
    best = min(ok, key=ok.get) if ok else 0.0
    res = {str(a): (round(s, 4) if s is not None else None) for a, s in score.items()}
    res['n'] = len(err[0.0])
    return best, res


def apply(market, daily, alpha):
    """market(run_series 결과)의 예측을 최근 5거래일 기준으로 옮김. 기준 주 뒤에 새 거래일이 있을 때만."""
    dp = daily_price(daily)
    anchor = market['last']['price']
    if not dp or not anchor:
        return None
    now5, ds = last_n(dp, max(dp))
    after = [d for d in ds if _d(d) >= _d(market['last']['week']) + dt.timedelta(days=7)]
    info = {'alpha': alpha, 'now5': round(now5) if now5 else None, 'days': [ds[0], ds[-1]] if ds else None, 'newDays': len(after)}
    if not now5 or not after or alpha == 0:
        info['applied'] = False
        return info
    f = (now5 / anchor) ** alpha
    for p in market['forecast']:
        for k in ('p', 'lo', 'hi', 'pPrice'):
            if p.get(k):
                p[k] = round(p[k] * f)
    info.update(applied=True, factor=round(f, 4))
    return info


LOG_FIELDS = ['run', 'market', 'anchor_week', 'h', 'week', 'p', 'lo', 'hi', 'up']


def log_and_score(path, out, today):
    """오늘 예측을 기록하고(같은 날 다시 돌리면 덮어씀), 실제가 나온 지난 예측을 채점."""
    rows = []
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = [r for r in csv.DictReader(f) if r.get('run') != today.isoformat()]
    for m in out['markets']:
        for p in m['forecast']:
            rows.append({'run': today.isoformat(), 'market': m['id'], 'anchor_week': m['last']['week'], 'h': p['h'], 'week': p['week'],
                         'p': p['p'], 'lo': p.get('lo') or '', 'hi': p.get('hi') or '', 'up': p.get('up') if p.get('up') is not None else ''})
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS); w.writeheader(); w.writerows(rows)
    os.replace(tmp, path)
    # 채점: 그 주가 다 지나고(다음 주 월요일 이후) 실제 주 평균이 있는 것만
    actual = {m['id']: {w: v for w, v in m['history'] if v} for m in out['markets']}
    by = {}
    for r in rows:
        wk = r['week']
        if _d(wk) + dt.timedelta(days=7) > today:
            continue
        a = actual.get(r['market'], {}).get(wk)
        if not a:
            continue
        p = float(r['p'])
        h = int(r['h'])
        g = by.setdefault((r['market'], 1 if h <= 1 else 2 if h <= 2 else 4 if h <= 4 else 8 if h <= 8 else 12), [])
        inside = (r['lo'] and r['hi'] and float(r['lo']) <= a <= float(r['hi']))
        g.append((abs(p / a - 1), inside))
    score = {}
    for (mk, h), v in by.items():
        score.setdefault(mk, {})[str(h)] = {'n': len(v), 'mape': round(sum(x for x, _ in v) / len(v), 4),
                                            'inBand': round(sum(1 for _, i in v if i) / len(v), 3)}
    runs = sorted({r['run'] for r in rows})
    return {'since': runs[0] if runs else None, 'runs': len(runs), 'score': score}
