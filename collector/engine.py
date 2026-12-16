"""쪽파 가격 예측 엔진 (파이썬판). web/engine.js 와 같은 계산을 한 줄씩 옮김.

유사연도(analog year) 예측 + 시점 고정(미래를 모르는) 백테스트 + 거리별 자동 개선.
규칙: 시점 t 의 예측은 t 주까지의 값만 본다. 날짜 'YYYY-MM-DD', 주는 월요일 시작.
추가 설치 없이 표준 라이브러리만 씀.
"""
import datetime as dt
import math

NAN = float('nan')
H = 12
EVAL_H = [1, 2, 4, 8, 12]
L_LIST = [4, 6, 8, 12]
S_MAX = 3
EPOCH = dt.date(1970, 1, 1)

# 소비자물가지수(2020=100, 연평균). 2015~2025 통계청 공표값, 2000~2014 공표 상승률로 거꾸로 계산한 근사값, 2026 추정.
CPI_DEFAULT = {2000: 63.1, 2001: 65.7, 2002: 67.6, 2003: 69.9, 2004: 72.4, 2005: 74.5, 2006: 76.1, 2007: 78.0,
               2008: 81.7, 2009: 84.0, 2010: 86.4, 2011: 89.9, 2012: 91.8, 2013: 93.0, 2014: 94.2,
               2015: 94.9, 2016: 95.8, 2017: 97.6, 2018: 99.1, 2019: 99.5, 2020: 100.0, 2021: 102.5,
               2022: 107.7, 2023: 111.6, 2024: 114.2, 2025: 116.6, 2026: 119.0}


def isnan(x):
    return x != x


def day_num(s):
    return (dt.date(int(s[0:4]), int(s[5:7]), int(s[8:10])) - EPOCH).days


def date_str(n):
    return (EPOCH + dt.timedelta(days=n)).isoformat()


def week_of(n):
    return (n + 3) // 7


def week_start(w):
    return w * 7 - 3


def make_deflator(table):
    ys = sorted(int(y) for y in table)
    pts = [((dt.date(y, 7, 1) - EPOCH).days, math.log(table[y] if y in table else table[str(y)])) for y in ys]

    def log_cpi(n):
        if n <= pts[0][0]:
            g = (pts[1][1] - pts[0][1]) / (pts[1][0] - pts[0][0])
            return pts[0][1] + g * (n - pts[0][0])
        for i in range(1, len(pts)):
            if n <= pts[i][0]:
                f = (n - pts[i - 1][0]) / (pts[i][0] - pts[i - 1][0])
                return pts[i - 1][1] + f * (pts[i][1] - pts[i - 1][1])
        a, b = pts[-2], pts[-1]
        return b[1] + (b[1] - a[1]) / (b[0] - a[0]) * (n - b[0])
    return log_cpi


class Weekly:
    pass


def build_weekly(daily, log_cpi=None, last_day=None, min_vol_frac=0.1):
    """daily: [{'d','tp','kg'}] → 주별 로그 가격(빈 주는 NaN). log_cpi 가 있으면 마지막 주 돈 가치로 환산."""
    if not daily:
        return None
    dn = [day_num(r['d']) for r in daily]
    ws = [week_of(n) for n in dn]
    w0 = min(ws)
    w1 = max(ws)
    ld = max(dn)
    if last_day:
        ld = max(ld, day_num(last_day))
    FULL = 3   # 월~목(4일)까지 자료가 있으면 그 주를 '찬 주'로 봄 → 예측 기준점이 늦어도 1주 안
    last_full = week_of(ld) if ld >= week_start(week_of(ld)) + FULL else week_of(ld) - 1
    if last_full > w1:
        w1 = last_full
    partial = None
    if week_of(ld) == w1 and ld < week_start(w1) + FULL and w1 > w0:
        partial = {'from': date_str(week_start(w1)), 'to': date_str(ld), 'tp': 0.0, 'kg': 0.0}
        for r, w in zip(daily, ws):
            if w == w1:
                partial['tp'] += r['tp']; partial['kg'] += r['kg']
        w1 -= 1
    n = w1 - w0 + 1
    tp = [0.0] * n
    kg = [0.0] * n
    for r, w in zip(daily, ws):
        if w <= w1:
            tp[w - w0] += r['tp']; kg[w - w0] += r['kg']
    lp = [NAN] * n
    for i in range(n):
        if not (kg[i] > 0 and tp[i] > 0):
            continue
        past = sorted(kg[j] for j in range(max(0, i - 52), i + 1) if kg[j] > 0)
        med = past[len(past) // 2]
        if kg[i] >= min_vol_frac * med:
            lp[i] = math.log(tp[i] / kg[i])
    nominal = list(lp)
    if log_cpi:
        ref = log_cpi(week_start(w1) + 3)
        for i in range(n):
            if not isnan(lp[i]):
                lp[i] -= log_cpi(week_start(w0 + i) + 3) - ref
    W = Weekly()
    W.w0, W.lp, W.kg, W.n, W.nominal, W.log_cpi, W.partial = w0, lp, kg, n, nominal, log_cpi, partial
    return W


def same_date_idx(w0, t, k):
    d = EPOCH + dt.timedelta(days=week_start(w0 + t))
    dd = 28 if (d.month == 2 and d.day == 29) else d.day
    return week_of((dt.date(d.year - k, d.month, dd) - EPOCH).days) - w0


class Cand:
    __slots__ = ('k', 's', 'c', 'shape', 'level', 'ratio')


class Cands(list):
    pass


def candidates_at(W, t, L):
    lp = W.lp
    out = Cands()
    x0 = t - L + 1
    if x0 < 0:
        return out
    xs = [lp[x0 + i] for i in range(L)]
    obs = [x for x in xs if not isnan(x)]
    need = math.ceil(0.6 * L)
    if len(obs) < need or isnan(lp[t]):
        return out
    mx = sum(obs) / len(obs)
    for k in range(1, 40):
        base = same_date_idx(W.w0, t, k)
        if base + S_MAX - L + 1 < 0:
            break
        for s in range(-S_MAX, S_MAX + 1):
            c = base + s
            if c - L + 1 < 0 or c + H > t:
                continue
            if isnan(lp[c]):
                continue
            pairs = [(lp[c - L + 1 + i], xs[i]) for i in range(L)]
            pairs = [(a, x) for a, x in pairs if not isnan(a) and not isnan(x)]
            na = len(pairs)
            if na < need:
                continue
            ma = sum(a for a, _ in pairs) / na
            mxp = sum(x for _, x in pairs) / na
            ss = sum(((x - mxp) - (a - ma)) ** 2 for a, x in pairs)
            cd = Cand()
            cd.k, cd.s, cd.c = k, s, c
            cd.shape = math.sqrt(ss / na)
            cd.level = abs(mx - ma)
            cd.ratio = [NAN] + [(lp[c + h] - lp[c]) if not isnan(lp[c + h]) else NAN for h in range(1, H + 1)]
            out.append(cd)
    return out


def clim_of(cands):
    if hasattr(cands, '_clim'):
        return cands._clim
    clim = [0.0] * (H + 1)
    cn = [0] * (H + 1)
    for c in cands:
        if c.s == 0:
            for h in range(1, H + 1):
                if not isnan(c.ratio[h]):
                    clim[h] += c.ratio[h]; cn[h] += 1
    cands._clim = (clim, cn)
    return cands._clim


def ranked_of(cands, S, lam):
    if not hasattr(cands, '_m'):
        cands._m = {}
    key = (S, lam)
    if key in cands._m:
        return cands._m[key]
    best = {}
    for c in cands:
        if abs(c.s) > S:
            continue
        d = c.shape + lam * c.level + 0.01 * abs(c.s)
        b = best.get(c.k)
        if b is None or d < b[1]:
            best[c.k] = (c, d)
    lst = sorted(best.values(), key=lambda x: x[1])   # 안정 정렬(JS 와 같은 동점 처리)
    cands._m[key] = lst
    return lst


def combine(cands, p):
    lst = ranked_of(cands, p['S'], p['lam'])
    if not cands:
        return None
    top = [] if p['gamma'] >= 1 else lst[:p['K']]
    clim, cn = clim_of(cands)
    r = [NAN] * (H + 1)
    for h in range(1, H + 1):
        sw = sv = 0.0
        for c, d in top:
            if not isnan(c.ratio[h]):
                w = 1 / (d + 0.02); sw += w; sv += w * c.ratio[h]
        an = sv / sw if sw else NAN
        cl = clim[h] / cn[h] if cn[h] else NAN
        if isnan(an):
            v = cl
        elif isnan(cl):
            v = an
        else:
            v = (1 - p['gamma']) * an + p['gamma'] * cl
        r[h] = NAN if isnan(v) else p['beta'] * v
    return r, top


CLIM = {'K': 1, 'S': 0, 'lam': 0, 'beta': 1, 'gamma': 1, 'L': 4}
DEFAULT = {'L': 8, 'K': 3, 'S': 0, 'lam': 0.5, 'beta': 1, 'gamma': 0}


def grid():
    g = []
    for L in L_LIST:
        for K in (1, 2, 3, 5):
            for S in (0, 1, 2, 3):
                for lam in (0, 0.5, 1):
                    for beta in (1, 0.7, 0.4):
                        for gamma in (0, 0.5):
                            g.append({'L': L, 'K': K, 'S': S, 'lam': lam, 'beta': beta, 'gamma': gamma})
    for beta in (1, 0.7, 0.4):
        g.append({'L': 4, 'K': 1, 'S': 0, 'lam': 0, 'beta': beta, 'gamma': 1})
    return g


def year_of_week(W, t):
    return (EPOCH + dt.timedelta(days=week_start(W.w0 + t))).year


def prepare(W, min_years=2):
    origins = []
    for t in range(52 * min_years, W.n - 1):
        if isnan(W.lp[t]):
            continue
        by_l = {L: candidates_at(W, t, L) for L in L_LIST}
        if not by_l[4]:
            continue
        actual = [NAN] * (H + 1)
        for h in range(1, H + 1):
            if t + h < W.n and not isnan(W.lp[t + h]):
                actual[h] = W.lp[t + h] - W.lp[t]
        clim, cn = clim_of(by_l[4])
        elig = [False] + [(not isnan(actual[h])) and cn[h] > 0 for h in range(1, H + 1)]
        fb = [NAN] + [clim[h] / cn[h] if cn[h] else NAN for h in range(1, H + 1)]
        origins.append({'t': t, 'year': year_of_week(W, t), 'byL': by_l, 'actual': actual, 'elig': elig, 'fb': fb})
    return origins


def ape(e):
    return abs(math.exp(e) - 1)


def mape(errs):
    return sum(ape(e) for e in errs) / len(errs) if errs else NAN


def quant(s, q):
    i = (len(s) - 1) * q
    lo, hi = math.floor(i), math.ceil(i)
    return s[lo] + (s[hi] - s[lo]) * (i - lo)


def near_h(h):
    best = EVAL_H[0]
    for b in EVAL_H[1:]:
        if abs(b - h) <= abs(best - h):
            best = b
    return best


def same_p(a, b):
    return all(a[k] == b[k] for k in ('L', 'K', 'S', 'lam', 'beta', 'gamma'))


MIN_TEST = 30


def sign(x):
    return (x > 0) - (x < 0)


def summary(ev, is_naive=False):
    o = {}
    v = []
    for h in EVAL_H:
        m = mape(ev['err'][h])
        o[h] = {'mape': m, 'n': len(ev['err'][h]), 'dir': NAN if (is_naive or not ev['dirN'][h]) else ev['dirHit'][h] / ev['dirN'][h]}
        if not isnan(m):
            v.append(m)
    o['avg'] = sum(v) / len(v) if v else NAN
    return o


def walk_forward(W, progress=None, eval_from=0):
    """eval_from: 이 주(인덱스)부터의 예측만 채점. 그 앞(예: KAMIS로 이어 붙인 옛 구간)은 닮은 해 후보·방식 고르기에만 씀."""
    origins = prepare(W, 2)
    G = grid()
    NH = len(EVAL_H)
    idx = [[i for i, o in enumerate(origins) if o['elig'][h]] for h in EVAL_H]
    pred, cum = [], []
    for g, p in enumerate(G):
        rs = []
        for o in origins:
            cm = combine(o['byL'][p['L']], p)
            rs.append(cm[0] if cm else None)
        pg, cg = [], []
        for hi, h in enumerate(EVAL_H):
            lst = idx[hi]
            pr = [0.0] * len(lst)
            cs = [0.0] * (len(lst) + 1)
            for j, oi in enumerate(lst):
                r = rs[oi]
                v = r[h] if r else NAN
                if isnan(v):
                    v = p['beta'] * origins[oi]['fb'][h]
                pr[j] = v
                cs[j + 1] = cs[j] + ape(v - origins[oi]['actual'][h])
            pg.append(pr); cg.append(cs)
        pred.append(pg); cum.append(cg)
        if progress and g % 100 == 0:
            progress(0.9 * g / len(G))
    g_def = next(i for i, p in enumerate(G) if same_p(p, DEFAULT))
    g_clim = next(i for i, p in enumerate(G) if same_p(p, CLIM))

    def idx_start(y):
        return week_of((dt.date(y, 1, 1) - EPOCH).days) - W.w0

    def known(hi, cut):
        h, lst = EVAL_H[hi], idx[hi]
        k = 0
        while k < len(lst) and origins[lst[k]]['t'] + h < cut:
            k += 1
        return k

    def pick(hi, k):
        if k < 10:
            return g_def
        best, bs = g_def, math.inf
        for g in range(len(G)):
            v = cum[g][hi][k] / k
            if v < bs:
                bs, best = v, g
        return best

    def new_acc():
        return {'err': {h: [] for h in EVAL_H}, 'dirHit': {h: 0 for h in EVAL_H}, 'dirN': {h: 0 for h in EVAL_H}}

    def add(acc, hi, j, pv):
        h = EVAL_H[hi]
        a = origins[idx[hi][j]]['actual'][h]
        acc['err'][h].append(pv - a)
        if abs(a) > 0.03:
            acc['dirN'][h] += 1
            if sign(pv) == sign(a):
                acc['dirHit'][h] += 1

    years = sorted({o['year'] for o in origins})
    test_years = [y for y in years if known(0, idx_start(y)) >= 40 and any(o['year'] == y and o['t'] >= eval_from for o in origins)]
    tot = {k: new_acc() for k in ('tuned', 'def', 'clim', 'naive')}
    per_year = []
    for Y in test_years:
        cut = idx_start(Y)
        yr = {k: new_acc() for k in ('tuned', 'def', 'clim', 'naive')}
        best = {}
        for hi in range(NH):
            g = pick(hi, known(hi, cut))
            best[EVAL_H[hi]] = G[g]
            for j, oi in enumerate(idx[hi]):
                if origins[oi]['year'] != Y or origins[oi]['t'] < eval_from:
                    continue
                for k, gg in (('tuned', g), ('def', g_def), ('clim', g_clim)):
                    add(yr[k], hi, j, pred[gg][hi][j]); add(tot[k], hi, j, pred[gg][hi][j])
                add(yr['naive'], hi, j, 0.0); add(tot['naive'], hi, j, 0.0)
        per_year.append({'year': Y, 'params': best, 'tuned': summary(yr['tuned']), 'def': summary(yr['def']),
                         'clim': summary(yr['clim']), 'naive': summary(yr['naive'], True)})
    final = {EVAL_H[hi]: G[pick(hi, len(idx[hi]))] for hi in range(NH)}
    qs = {}
    for h in EVAL_H:
        e = sorted(tot['tuned']['err'][h])
        qs[h] = (quant(e, 0.1), quant(e, 0.9)) if len(e) >= MIN_TEST else None
    band = {}
    for h in range(1, H + 1):
        lows = [x for x in EVAL_H if x <= h]
        lo = lows[-1] if lows else None
        hi2 = next(x for x in EVAL_H if x >= h)
        if lo is None:
            lo = hi2
        A, B = qs[lo], qs[hi2]
        if not A or not B:
            band[h] = None
            continue
        f = 0 if hi2 == lo else (h - lo) / (hi2 - lo)
        band[h] = (A[0] + f * (B[0] - A[0]), A[1] + f * (B[1] - A[1]))
    overall = {'tuned': summary(tot['tuned']), 'def': summary(tot['def']), 'clim': summary(tot['clim']), 'naive': summary(tot['naive'], True)}
    if progress:
        progress(1)
    return {'testYears': test_years, 'perYear': per_year, 'finalParams': final, 'band': band, 'overall': overall,
            'errs': {h: sorted(tot['tuned']['err'][h]) for h in EVAL_H},
            'insufficient': not (overall['tuned'][1]['n'] >= MIN_TEST), 'nOrigins': len(origins)}


def forecast_now(W, pm, band):
    t = W.n - 1
    while t > W.n - 4 and t > 0 and isnan(W.lp[t]):
        t -= 1
    if isnan(W.lp[t]):
        return None
    a = W.lp[t]
    pts = []
    def r_of(p, h):
        cm = combine(candidates_at(W, t, p['L']), p)
        r = cm[0][h] if cm else NAN
        if isnan(r):
            c4 = combine(candidates_at(W, t, 4), CLIM)
            r = p['beta'] * c4[0][h] if c4 else NAN
        return r

    for h in range(1, H + 1):
        # 검증한 거리(1·2·4·8·12주) 사이는 앞뒤 거리의 방식으로 각각 예측해 거리 비율로 섞음
        # (가장 가까운 방식 하나만 쓰면 방식이 바뀌는 주에서 곡선이 계단처럼 튐)
        lows = [x for x in EVAL_H if x <= h]
        lo = lows[-1] if lows else EVAL_H[0]
        hi = next(x for x in EVAL_H if x >= h)
        if lo == hi:
            r = r_of(pm[lo], h)
        else:
            f = (h - lo) / (hi - lo)
            ra, rb = r_of(pm[lo], h), r_of(pm[hi], h)
            r = rb if isnan(ra) else ra if isnan(rb) else (1 - f) * ra + f * rb
        if isnan(r):
            continue
        infl = (W.log_cpi(week_start(W.w0 + t + h) + 3) - W.log_cpi(week_start(W.w0 + W.n - 1) + 3)) if W.log_cpi else 0
        mid = a + r + infl
        b = band.get(h) if band else None
        pts.append({'h': h, 'date': date_str(week_start(W.w0 + t + h)), 'p': math.exp(mid),
                    'lo': math.exp(mid - b[1]) if b else None, 'hi': math.exp(mid - b[0]) if b else None})
    if not pts:
        return None
    ap = next((pm[h] for h in EVAL_H if pm.get(h) and pm[h]['gamma'] < 1), DEFAULT)
    apk = dict(ap, K=max(ap['K'], 3))
    cmA = combine(candidates_at(W, t, ap['L']), apk)
    y0 = year_of_week(W, t)
    analogs = [{'year': y0 - c.k, 'shift': c.s, 'dist': d, 'c': c.c} for c, d in (cmA[1] if cmA else [])]
    nom_a = a + (W.log_cpi(week_start(W.w0 + t) + 3) - W.log_cpi(week_start(W.w0 + W.n - 1) + 3)) if W.log_cpi else a
    return {'t': t, 'anchor': math.exp(nom_a), 'anchorDate': date_str(week_start(W.w0 + t)), 'pts': pts,
            'analogs': analogs, 'stale': t < W.n - 1}
