"""산지 날씨 → 가격: '올해와 날씨가 닮은 해'를 찾아 그 해 가격 흐름을 빌려 보고, 실제로 예측이 나아지는지 검증.

규칙
- 산지 비중: 경매 자료의 출하지(깐쪽파, 10~3월 출하분) kg 비중. 시·군 이름이 관측소와 같으면 그 관측소, 아니면 그 도의 관측소 평균.
  출하지 자료가 없으면 충청·전북·전남·제주를 같은 비중으로 두고 '추측'이라고 표시.
- 비교 기간: 그해 9월 1일 ~ 오늘과 같은 월·일 (예측 시점에 이미 아는 날씨만).
- 검증: 해마다 '그해보다 앞선 해들만' 후보로 써서 맞혀 봄(미래를 모른다고 가정). 앞선 해가 8개 이상일 때부터 채점.
- 채택: 시험한 해가 12개 이상이고, 평년 흐름보다 평균 오차가 5% 이상 작고, 이긴 해가 60% 이상일 때만 예측에 반영.
"""
import csv, datetime as dt, math, os

PROV_STN = {
    '충남': [129, 133, 177, 232, 235, 236, 238, 239], '충북': [127, 131, 221, 226],
    '전북': [140, 146, 172, 243, 244, 245, 247, 251, 254],
    '전남': [156, 165, 168, 170, 174, 175, 252, 258, 259, 260, 261, 262, 266, 268],
    '제주': [184, 185, 188, 189],
}
PROV_NAMES = [('충청남도', '충남'), ('충남', '충남'), ('대전', '충남'), ('세종', '충남'), ('충청북도', '충북'), ('충북', '충북'),
              ('전라북도', '전북'), ('전북', '전북'), ('전라남도', '전남'), ('전남', '전남'), ('광주', '전남'), ('제주', '제주')]
FEATS = [('rain', '강수량(mm)'), ('heavy', '큰비 일수(50mm↑)'), ('rain30', '최근30일 강수(mm)'), ('hail', '우박 일수'),
         ('snow', '눈 온 날'), ('ta', '평균기온(℃)'), ('ta30', '최근30일 기온(℃)'), ('cold', '영하 일수'), ('sun', '일조(시간)')]
SHORT = {'rain': '비', 'heavy': '큰비', 'rain30': '최근비', 'hail': '우박', 'snow': '눈', 'ta': '기온', 'ta30': '최근기온', 'cold': '영하', 'sun': '일조'}
# 관측소가 없는 주요 산지 시·군 → 가장 가까운 관측소들
NEAR = {'예산': [177, 129], '아산': [232], '당진': [129], '서천': [235, 140], '홍성': [177], '태안': [129],
        '북제주': [184, 185], '제주': [184, 185], '남제주': [189, 188], '서귀포': [189, 188],
        '논산': [236], '공주': [236, 133], '청양': [235, 236], '신안': [165], '무안': [165], '영암': [165, 261],
        '음성': [131, 127], '진천': [131], '김제': [146, 243], '익산': [146, 140]}
PERM = 300   # 무작위로 고른 해와 비교하는 횟수
HORIZONS = [4, 8, 12]
MIN_PAST, MIN_TEST, K = 8, 12, 3


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_weather(path):
    W, names = {}, {}
    if not os.path.exists(path):
        return W, names
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        s = int(r['stn_id'])
        names[s] = r['stn_name']
        W.setdefault(s, {})[r['date']] = r
    return W, names


def prov_of(plor):
    for k, v in PROV_NAMES:
        if plor.startswith(k):
            return v
    return None


def shares(plor_rows, names, today):
    """출하지 비중 → {관측소: 비중}, 설명표"""
    tot, by = 0.0, {}
    since = (today - dt.timedelta(days=365 * 4)).isoformat()
    for r in plor_rows:
        if '깐' not in r.get('variety', '') or r['date'] < since or int(r['date'][5:7]) not in (10, 11, 12, 1, 2, 3):
            continue
        kg = fnum(r.get('total_kg')) or 0
        by[r['plor']] = by.get(r['plor'], 0) + kg
        tot += kg
    if tot <= 0:
        w = {}
        for p in ('충남', '충북', '전북', '전남', '제주'):
            for s in PROV_STN[p]:
                w[s] = 0.2 / len(PROV_STN[p])   # 5개 도 같은 비중(추측)
        return w, [], True
    stn_by_name = {}   # '진도'→[진도(첨찰산), 진도군] 처럼 같은 곳 관측소는 묶어서 씀(해마다 있는 쪽이 채움)
    for s, n in names.items():
        stn_by_name.setdefault(n.replace('군', '').replace('시', '').replace('(첨찰산)', ''), []).append(s)
    w, table, other = {}, [], 0.0
    for plor, kg in sorted(by.items(), key=lambda x: -x[1]):
        sh = kg / tot
        prov = prov_of(plor)
        town = plor.split()[-1] if len(plor.split()) > 1 else ''
        key = town.replace('군', '').replace('시', '')
        near = [s for s in NEAR.get(key, []) if s in names] if prov else []
        if near and key not in stn_by_name:
            for s in near:
                w[s] = w.get(s, 0) + sh / len(near)
            how = '가까운 관측소 ' + '·'.join(names[s] for s in near)
        elif key in stn_by_name and prov:
            for s in stn_by_name[key]:
                w[s] = w.get(s, 0) + sh / len(stn_by_name[key])
            how = '관측소 ' + '·'.join(names[s] for s in stn_by_name[key])
        elif prov:
            for s in PROV_STN[prov]:
                w[s] = w.get(s, 0) + sh / len(PROV_STN[prov])
            how = prov + ' 평균'
        else:
            other += sh
            how = '날씨 미반영(산지 밖)'
        table.append({'plor': plor, 'share': round(sh, 4), 'how': how})
    t = sum(w.values())
    w = {s: v / t for s, v in w.items()} if t else w
    return w, table[:15], False


def season_feats(W, wts, Y, md_end):
    """Y년 9월 1일 ~ 그해(또는 다음해) md_end 까지 관측소 가중 평균 지표"""
    a = dt.date(Y, 9, 1)
    m, d = md_end
    b = dt.date(Y if m >= 9 else Y + 1, m, min(d, 28) if m == 2 else d)
    b30 = b - dt.timedelta(days=30)
    acc = {k: 0.0 for k, _ in FEATS}
    wsum = {k: 0.0 for k, _ in FEATS}
    valid = 0.0
    for s, w in wts.items():
        days = W.get(s)
        if not days:
            continue
        rain = heavy = r30 = hail = snow = cold = 0.0
        ta, ta30, sun = [], [], 0.0
        n = 0
        x = a
        while x <= b:
            r = days.get(x.isoformat())
            x += dt.timedelta(days=1)
            if not r:
                continue
            n += 1
            rr = fnum(r['rain_mm']) or 0
            rain += rr; heavy += rr >= 50; hail += (r.get('hail') == '1')
            snow += ((fnum(r['new_snow_cm']) or 0) > 0) or ('눈' in (r.get('phenomena') or ''))
            t = fnum(r['avg_ta'])
            if t is not None:
                ta.append(t)
            mn = fnum(r['min_ta'])
            cold += mn is not None and mn < 0
            sun += fnum(r['sun_hr']) or 0
            if x - dt.timedelta(days=1) > b30:
                r30 += rr
                if t is not None:
                    ta30.append(t)
        full = (b - a).days + 1
        if n < 0.85 * full or not ta:
            continue
        sc = full / n
        v = {'rain': rain * sc, 'heavy': heavy * sc, 'rain30': r30, 'hail': hail, 'snow': snow * sc, 'ta': sum(ta) / len(ta),
             'ta30': sum(ta30) / len(ta30) if ta30 else None, 'cold': cold * sc, 'sun': sun * sc}
        valid += w
        for k in acc:
            if v[k] is not None:
                acc[k] += w * v[k]; wsum[k] += w
    total = sum(wts.values())
    # 그해 자료가 있는 관측소 비중이 70% 미만이면 그해는 뺌(해마다 다른 관측소 조합으로 비교되는 것 방지)
    if total <= 0 or valid < 0.7 * total or any(wsum[k] < 0.5 * valid for k in acc):
        return None
    return {k: acc[k] / wsum[k] for k in acc}


def outcomes(weekly, Y, md_end):
    """기준일 직전 2주 평균 대비 h주 뒤(앞뒤 1주 평균) 로그 변화. weekly: {월요일 날짜: 가격}"""
    m, d = md_end
    b = dt.date(Y if m >= 9 else Y + 1, m, min(d, 28) if m == 2 else d)
    mon = b - dt.timedelta(days=b.weekday())

    def avg(c, span):
        v = [weekly.get((c + dt.timedelta(weeks=i)).isoformat()) for i in span]
        v = [x for x in v if x]
        return sum(v) / len(v) if v else None
    base = avg(mon, (-1, -2))
    out = {}
    for h in HORIZONS:
        f = avg(mon, (h - 1, h, h + 1))
        out[h] = math.log(f / base) if base and f else None
    return out


def zdist(a, b, mu, sd):
    return math.sqrt(sum(((a[k] - b[k]) / sd[k]) ** 2 for k in mu if sd[k] > 0))


def stats(rows):
    mu = {k: sum(r[k] for r in rows) / len(rows) for k, _ in FEATS}
    sd = {k: math.sqrt(sum((r[k] - mu[k]) ** 2 for r in rows) / max(1, len(rows) - 1)) for k, _ in FEATS}
    return mu, sd


def run(weather_path, plor_rows, weekly, today, log=print):
    W, names = load_weather(weather_path)
    if not W:
        return {'ok': False, 'why': '날씨 자료 없음'}
    last = max(max(d) for d in W.values())
    asof = min(dt.date.fromisoformat(last), today)
    md = (asof.month, asof.day)
    Ycur = asof.year if asof.month >= 9 else asof.year - 1
    wts, table, guessed = shares(plor_rows, names, today)
    years = sorted({int(d[:4]) for s in W.values() for d in s})
    F, O = {}, {}
    for Y in range(years[0], Ycur + 1):
        f = season_feats(W, wts, Y, md)
        if f:
            F[Y] = f
            if Y < Ycur:
                O[Y] = outcomes(weekly, Y, md)
    past = [Y for Y in sorted(F) if Y < Ycur and all(O[Y].get(h) is not None for h in HORIZONS)]
    res = {'ok': True, 'asof': asof.isoformat(), 'window': '9월 1일 ~ %d월 %d일' % md, 'season': Ycur, 'shares': table,
           'sharesGuessed': guessed, 'years': [past[0], past[-1]] if past else None, 'nYears': len(past),
           'features': [{'k': k, 'name': n, 'short': SHORT[k]} for k, n in FEATS]}
    if Ycur not in F or len(past) < MIN_PAST + 2:
        res.update(ok=False, why='비교할 해가 %d개뿐(최소 %d)' % (len(past), MIN_PAST + 2))
        return res
    # 올해 지표의 평년 대비
    mu, sd = stats([F[Y] for Y in past])
    res['now'] = [{'k': k, 'name': n, 'value': round(F[Ycur][k], 1), 'normal': round(mu[k], 1),
                   'z': round((F[Ycur][k] - mu[k]) / sd[k], 2) if sd[k] else 0} for k, n in FEATS]
    # 산지별(도) 올해 평년 대비 — 사람이 보기용
    prov = []
    for p, stns in PROV_STN.items():
        pw = {s: 1 / len(stns) for s in stns}
        fy = {Y: season_feats(W, pw, Y, md) for Y in past + [Ycur]}
        ok = [fy[Y] for Y in past if fy[Y]]
        if fy[Ycur] and len(ok) >= MIN_PAST:
            m2, s2 = stats(ok)
            prov.append({'prov': p, 'z': {k: round((fy[Ycur][k] - m2[k]) / s2[k], 2) if s2[k] else 0 for k, _ in FEATS},
                         'value': {k: round(fy[Ycur][k], 1) for k, _ in FEATS}})
    res['provinces'] = prov
    # 미래를 모른다고 가정한 검증: Y를 맞힐 때 Y보다 앞선 해만 씀
    tests = {h: [] for h in HORIZONS}
    for i, Y in enumerate(past):
        prior = past[:i]
        if len(prior) < MIN_PAST:
            continue
        m3, s3 = stats([F[y] for y in prior])
        near = sorted(prior, key=lambda y: zdist(F[y], F[Y], m3, s3))[:K]
        for h in HORIZONS:
            clim = sum(O[y][h] for y in prior) / len(prior)
            wx = sum(O[y][h] for y in near) / K
            adj = clim + 0.5 * (wx - clim)
            tests[h].append({'year': Y, 'actual': O[Y][h], 'clim': clim, 'wx': adj, 'near': near})
    # 무작위 비교: 날씨와 상관없이 앞선 해 3개를 아무렇게나 골라도 이만큼 맞는지(우연인지) 확인
    import random
    rnd = random.Random(12345)
    perm = {h: [] for h in HORIZONS}
    for _ in range(PERM):
        e = {h: 0.0 for h in HORIZONS}
        cnt = 0
        for i, Y in enumerate(past):
            prior = past[:i]
            if len(prior) < MIN_PAST:
                continue
            pick = rnd.sample(prior, K)
            cnt += 1
            for h in HORIZONS:
                clim = sum(O[y][h] for y in prior) / len(prior)
                e[h] += abs(O[Y][h] - (clim + 0.5 * (sum(O[y][h] for y in pick) / K - clim)))
        for h in HORIZONS:
            perm[h].append(e[h] / cnt if cnt else 0)
    verdict = {}
    for h in HORIZONS:
        t = tests[h]
        if len(t) < MIN_TEST:
            verdict[h] = {'n': len(t), 'use': False, 'why': '시험한 해 %d개(최소 %d)' % (len(t), MIN_TEST)}
            continue
        ec = sum(abs(x['actual'] - x['clim']) for x in t) / len(t)
        ew = sum(abs(x['actual'] - x['wx']) for x in t) / len(t)
        wins = sum(abs(x['actual'] - x['wx']) < abs(x['actual'] - x['clim']) for x in t)
        pv = sum(x <= ew for x in perm[h]) / len(perm[h]) if perm[h] else 1.0
        use = ew < 0.95 * ec and wins >= 0.6 * len(t) and pv <= 0.05
        why = '채택' if use else ('오차가 충분히 줄지 않음' if ew >= 0.95 * ec else '이긴 해가 60% 미만' if wins < 0.6 * len(t)
                                  else '무작위로 고른 해와 차이가 작음(우연일 수 있음)')
        verdict[h] = {'n': len(t), 'errClim': round(ec, 4), 'errWx': round(ew, 4), 'wins': wins, 'p': round(pv, 3), 'use': use, 'why': why}
    # 한 번에 판정: 거리(4·8·12주)마다 따로 고르면 실행할 때마다 통과하는 거리가 바뀌기 쉬움(여러 번 시험하면 하나는 우연히 통과).
    # 세 거리 오차를 합쳐 한 번만 검사하고, 통과하면 모든 거리에, 아니면 어디에도 넣지 않음.
    ok_h = [h for h in HORIZONS if verdict[h].get('errClim') is not None]
    overall = {'use': False, 'why': '시험한 해 부족'}
    if len(ok_h) == len(HORIZONS):
        ec = sum(verdict[h]['errClim'] for h in HORIZONS) / len(HORIZONS)
        ew = sum(verdict[h]['errWx'] for h in HORIZONS) / len(HORIZONS)
        wins = sum(verdict[h]['wins'] for h in HORIZONS); n = sum(verdict[h]['n'] for h in HORIZONS)
        tot = [sum(perm[h][i] for h in HORIZONS) / len(HORIZONS) for i in range(len(perm[HORIZONS[0]]))]
        pv = sum(x <= ew for x in tot) / len(tot) if tot else 1.0
        use = ew < 0.95 * ec and wins >= 0.6 * n and pv <= 0.05
        overall = {'errClim': round(ec, 4), 'errWx': round(ew, 4), 'wins': wins, 'n': n, 'p': round(pv, 3), 'use': use,
                   'why': '채택' if use else ('오차가 충분히 줄지 않음' if ew >= 0.95 * ec else '이긴 경우가 60% 미만' if wins < 0.6 * n
                                            else '무작위로 고른 해와 차이가 작음(우연일 수 있음)')}
    for h in HORIZONS:
        verdict[h]['use'] = overall['use']
        verdict[h]['why'] = '참고(판정은 합쳐서)'
    res['overall'] = overall
    res['verdict'] = {str(h): v for h, v in verdict.items()}
    res['tests'] = {str(h): [{'year': x['year'], 'actual': round(x['actual'], 3), 'clim': round(x['clim'], 3), 'wx': round(x['wx'], 3)}
                             for x in tests[h]] for h in HORIZONS}
    # 올해와 닮은 해 + 그 해들이 그 뒤 어떻게 갔나
    near = sorted(past, key=lambda y: zdist(F[y], F[Ycur], mu, sd))[:5]
    clim = {h: sum(O[y][h] for y in past) / len(past) for h in HORIZONS}
    res['analogs'] = [{'year': y, 'dist': round(zdist(F[y], F[Ycur], mu, sd), 2),
                       'chg': {str(h): round(math.exp(O[y][h]) - 1, 3) for h in HORIZONS}} for y in near]
    res['clim'] = {str(h): round(math.exp(clim[h]) - 1, 3) for h in HORIZONS}
    wxa = {h: sum(O[y][h] for y in near[:K]) / K for h in HORIZONS}
    res['shift'] = {str(h): round(0.5 * (wxa[h] - clim[h]), 4) if verdict[h]['use'] else 0.0 for h in HORIZONS}
    res['shiftRaw'] = {str(h): round(0.5 * (wxa[h] - clim[h]), 4) for h in HORIZONS}
    res['used'] = any(v['use'] for v in verdict.values())
    res['byYear'] = {str(Y): {k: round(v, 2) for k, v in F[Y].items()} for Y in F}
    # 우박·하품 관계는 등급 자료가 있으면 pipeline 에서 덧붙임
    return res


def shift_at(res, h):
    """예측 h주 뒤에 더할 로그 보정(채택된 거리만, 사이 주는 선형)."""
    if not res or not res.get('used'):
        return 0.0
    pts = [(0, 0.0)] + [(x, res['shift'][str(x)]) for x in HORIZONS]
    for (a, va), (b, vb) in zip(pts, pts[1:]):
        if a <= h <= b:
            return va + (vb - va) * (h - a) / (b - a)
    return pts[-1][1]
