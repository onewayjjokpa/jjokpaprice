"""매 실행마다 자동으로 하는 비판적 점검 + 제언. results.json 의 review 와 data/report.txt 를 만듦.

항목 수준: '문제'(결과를 믿기 어려움) / '주의'(한계가 있음) / '확인'(점검 통과) / '제언'(다음에 할 일)
"""
import datetime as dt, math, os

H_SHOW = ['1', '2', '4', '8', '12']
LOW_GRADE = ('하', '등외', '보통', '중')   # 이 글자가 들어간 등급을 '하품 쪽'으로 봄


def pct(v):
    return '-' if v is None else '%.1f%%' % (v * 100)


def trading_days(a, b):
    n, d = 0, a
    while d <= b:
        n += d.weekday() != 6
        d += dt.timedelta(days=1)
    return n


def corr(x, y):
    n = len(x)
    if n < 4:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x)); sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy) if sx and sy else None


def review(out, data, today):
    R = []

    def add(level, area, text):
        R.append({'level': level, 'area': area, 'text': text})

    # ---------- 자료 ----------
    ai = out.get('auctionInfo') or {}
    for name, start, calls in (('정산', dt.date(2018, 1, 1), 7), ('원천', dt.date(2015, 1, 1), 7)):
        i = ai.get(name) or {}
        end = today - dt.timedelta(days=1)
        if name == '원천' and i.get('to'):
            end = dt.date.fromisoformat(i['to'])   # 원천은 최근 몇 달이 늦게 올라옴 → 받은 마지막 날까지로 셈
        need = trading_days(start, end)
        have = i.get('days') or 0
        if not have:
            add('주의', '자료', '경락가 %s 자료가 아직 없습니다(%s~ 받는 중). run_all 을 하루 한 번씩 돌리면 이어서 받습니다.' % (name, start.year))
        else:
            frac = min(1, have / max(1, need * 0.85))
            gap = (dt.date.fromisoformat(i['from']) - start).days if i.get('from') else 0
            if gap > 45:
                add('주의', '자료', '경락가 %s: %s~%s, %d일. %s~%s 구간이 아직 남았습니다(다음 실행 때 이어서 받음).' % (
                    name, i['from'], i['to'], have, start.isoformat(), i['from']))
            elif frac < 0.97:
                left = max(0, int(need * 0.85) - have)
                add('주의', '자료', '경락가 %s: %s~%s, %d일(전체의 약 %d%%). 남은 약 %d일은 하루 한도 때문에 %d번 더 실행해야 다 받습니다.' % (
                    name, i['from'], i['to'], have, frac * 100, left, math.ceil(left * calls * 1.15 / 9000)))
            else:
                add('확인', '자료', '경락가 %s: %s~%s, %d일 다 받음.' % (name, i['from'], i['to'], have))
    c = ai.get('정산vs원천') or {}
    if c.get('n'):
        if abs(c['median']) > 0.05 or (c.get('p90abs') or 0) > 0.2:
            add('문제', '자료', '같은 날·시장인데 정산과 원천 경락가가 다릅니다(중앙값 %+.1f%%, 90%%가 ±%.0f%% 안). 단위·포장 해석을 다시 봐야 합니다.' % (
                c['median'] * 100, c['p90abs'] * 100))
        else:
            add('확인', '자료', '정산과 원천 경락가가 일치합니다(%d일 비교, 중앙값 차이 %+.1f%%).' % (c['n'], c['median'] * 100))
    try:
        age = (today - dt.date.fromisoformat(out['lastData'])).days
        if age > 3:
            add('주의', '자료', '마지막 자료가 %s(%d일 전)입니다. 수집이 멈췄는지 run_log.txt 를 확인하세요.' % (out['lastData'], age))
    except Exception:
        pass
    temp = [m['label'] for m in out['markets'] if m.get('basis') != '경락가']
    if temp:
        add('주의', '자료', '%s 은(는) 경락가가 아직 짧아 KAMIS 도매가(중도매인 판매가)로 임시 계산했습니다. 경락가가 약 1.5년치 쌓이면 자동으로 바뀝니다.' % ', '.join(temp))
    bad = [(m['label'], (m.get('splice') or {}).get('cv')) for m in out['markets'] if (m.get('splice') or {}).get('used') and ((m.get('splice') or {}).get('cv') or 0) > 0.15]
    if bad:
        add('주의', '자료', '경락가/KAMIS 비율이 해마다 달라서(%s) 경락가 이전(2015년 이전) 닮은 해 후보는 덜 믿을 만합니다.' % ', '.join('%s %.0f%%' % (l, c * 100) for l, c in bad))

    # ---------- 엔진 ----------
    for m in out['markets']:
        a = m['accuracy']
        lab = '%s[%s]' % (m['label'], m.get('basis', ''))
        if m.get('insufficient') or not m.get('testYears'):
            add('문제', '엔진', '%s: 채점할 기간이 너무 짧아 정확도를 못 냈습니다. 예측은 참고만.' % lab)
            continue
        ty = m['testYears']
        if len(ty) < 5:
            add('주의', '엔진', '%s: 채점한 해가 %d개(%s~%s)뿐이라 정확도 숫자가 흔들릴 수 있습니다.' % (lab, len(ty), ty[0], ty[-1]))
        worse = [h for h in H_SHOW if a['tuned'][h]['mape'] and a['clim'][h]['mape'] and a['tuned'][h]['mape'] > a['clim'][h]['mape'] * 1.02]
        if worse:
            add('주의', '엔진', '%s: %s주 뒤는 엔진이 "예년 평균 흐름"보다 못합니다. 그 거리는 예년 평균을 믿는 편이 낫습니다.' % (lab, '·'.join(worse)))
        lose_naive = [h for h in H_SHOW if a['tuned'][h]['mape'] and a['naive'][h]['mape'] and a['tuned'][h]['mape'] > a['naive'][h]['mape']]
        if lose_naive:
            add('문제', '엔진', '%s: %s주 뒤는 "지금 값 그대로"보다도 못합니다.' % (lab, '·'.join(lose_naive)))
        py = [y for y in m['perYear'] if y['tuned'] is not None]
        if len(py) >= 6:
            rec = sum(y['tuned'] for y in py[-3:]) / 3
            old = sum(y['tuned'] for y in py[:-3]) / (len(py) - 3)
            if rec > old * 1.25:
                add('주의', '엔진', '%s: 최근 3년 오차(%s)가 그 전(%s)보다 큽니다. 시장 구조(산지·유통)가 바뀌었을 수 있습니다.' % (lab, pct(rec), pct(old)))
        if m['label'] == '전국':
            add('확인', '엔진', '%s: 평균 오차 엔진 %s / 그대로 %s / 예년평균 %s · 1주 %s, 4주 %s, 12주 %s · 방향 적중(4주) %s' % (
                lab, pct(a['tuned']['avg']), pct(a['naive']['avg']), pct(a['clim']['avg']), pct(a['tuned']['1']['mape']),
                pct(a['tuned']['4']['mape']), pct(a['tuned']['12']['mape']), pct(a['tuned']['4']['dir'])))
    if any((m.get('splice') or {}).get('used') for m in out['markets']):
        add('주의', '엔진', '옛날(KAMIS) 구간을 경락가 수준으로 맞출 때 쓴 비율은 겹치는 전 기간에서 냈습니다. 닮은 해의 오르내림 비율에는 영향이 없고 가격 수준 비교에만 조금 들어갑니다.')
    add('주의', '엔진', '80% 범위는 과거 채점 오차에서 잡은 것이라, 과거에 없던 충격(큰 한파·수입 급증)이 오면 범위를 벗어날 수 있습니다.')

    # ---------- 날씨 ----------
    wx = out.get('weather') or {}
    if not wx.get('ok'):
        add('주의', '날씨', '날씨 검증을 못 했습니다: %s' % wx.get('why', '?'))
    else:
        add('주의', '날씨', '산지 비중은 최근 4년 출하로 정해 과거 해에도 똑같이 씁니다. 산지가 크게 옮겨 간 해가 있으면 그 해 날씨 비교는 덜 정확합니다.')
        if wx.get('sharesGuessed'):
            add('주의', '날씨', '산지 비중을 출하지 자료로 못 정해서 충남·충북·전북·전남·제주를 같은 비중으로 두었습니다(추측). 원천 자료가 쌓이면 자동으로 바뀝니다.')
        else:
            top = ', '.join('%s %.0f%%' % (s['plor'], s['share'] * 100) for s in wx['shares'][:6])
            add('확인', '날씨', '산지 비중(최근 4년 겨울 깐쪽파 출하 kg): ' + top)
            out_share = sum(s['share'] for s in wx['shares'] if '미반영' in s['how'])
            if out_share > 0.2:
                add('주의', '날씨', '출하량의 %.0f%%가 날씨를 받지 않는 지역(경상·강원 등)에서 옵니다. 관측소 추가를 검토하세요.' % (out_share * 100))
        if wx['nYears'] < 15:
            add('주의', '날씨', '날씨로 비교할 겨울이 %d번뿐입니다. 지표 9개를 이 정도 해로 고르면 우연히 맞는 패턴이 쉽게 생깁니다.' % wx['nYears'])
        ov = wx.get('overall') or {}
        if ov.get('errClim') is not None:
            add('확인' if ov['use'] else '주의', '날씨', '날씨 판정(4·8·12주 합쳐서): 오차 %s vs 예년 평균 %s, 이긴 경우 %d/%d, 우연일 확률 %.1f%% → %s' % (
                pct(ov['errWx']), pct(ov['errClim']), ov['wins'], ov['n'], ov['p'] * 100, ov['why']))
        for h, v in wx.get('verdict', {}).items():
            if v.get('errClim') is not None:
                add('확인', '날씨', '  %s주 뒤: 날씨 닮은 해 반영 오차 %s vs 예년 평균 %s, 이긴 해 %d/%d, 우연일 확률 %s → %s' % (
                    h, pct(v['errWx']), pct(v['errClim']), v['wins'], v['n'], '-' if v.get('p') is None else '%.1f%%' % (v['p'] * 100), v['why']))
            else:
                add('주의', '날씨', '%s주 뒤: %s → 반영 안 함' % (h, v['why']))
        hi = [x for x in wx.get('now', []) if abs(x['z']) >= 1]
        if hi:
            add('확인', '날씨', '올해(%s) 산지 날씨 중 평년과 크게 다른 것: %s' % (wx['window'], ', '.join(
                '%s %s(평년 %s)' % (x['name'], x['value'], x['normal']) for x in hi)))
        for p in wx.get('provinces', []):
            z = [(k, v) for k, v in p['z'].items() if abs(v) >= 1.5]
            if z:
                names = {f['k']: f['name'] for f in wx['features']}
                add('확인', '날씨', '%s: %s' % (p['prov'], ', '.join('%s %s(평년보다 %s)' % (names[k], p['value'][k], '많음/높음' if v > 0 else '적음/낮음') for k, v in z)))
        # 우박 → 하품
        g = wx.get('grades') or {}
        top = [max(gs.values()) for gs in g.values() if gs]
        if top and min(top) > 0.8:
            add('주의', '날씨', '경매 등급이 거의 다 "%s"(%.0f%% 이상)로 찍혀 있어 등급으로는 하품을 구분할 수 없습니다. 그래서 우박 피해는 등급 대신 "낮은 값 물량 비중"(아래 하품 항목)으로 봅니다.' % (
                max(list(g.values())[-1], key=list(g.values())[-1].get), min(top) * 100))
        elif len(g) >= 6:
            xs, ys = [], []
            for s, gs in g.items():
                f = (wx.get('byYear') or {}).get(s)
                if f:
                    xs.append(f['hail']); ys.append(sum(v for k, v in gs.items() if any(c in k for c in LOW_GRADE)))
            r = corr(xs, ys)
            add('확인' if r is not None else '주의', '날씨', '우박 일수와 하품 쪽 등급 비중의 상관: %s (%d개 겨울). 등급 이름: %s' % (
                '-' if r is None else '%.2f' % r, len(xs), ', '.join(sorted({k for gs in g.values() for k in gs})[:10])))
        else:
            add('주의', '날씨', '등급별 경락 자료가 %d개 겨울뿐이라 우박→하품 관계는 아직 못 봅니다.' % len(g))

    # ---------- 하품(낮은 값 물량) ----------
    ls = (wx.get('lowShare') or {}).get('seasons') or {}
    by = wx.get('byYear') or {}
    pairs = [(by[s]['hail'], v['all']) for s, v in ls.items() if s in by and v.get('all') is not None and int(s) < int(wx.get('season', 9999))]
    if len(pairs) >= 5:
        r = corr([a for a, _ in pairs], [b for _, b in pairs])
        add('확인', '하품', '낮은 값 물량 비중(그날 중앙값의 70%% 미만)과 산지 우박 일수의 상관: %s (%d개 겨울). %s' % (
            '-' if r is None else '%.2f' % r, len(pairs),
            '표본이 적어 아직 판단 보류.' if len(pairs) < 10 else ('우박이 많은 겨울에 하품이 늘었습니다.' if r and r > 0.4 else '뚜렷한 관계는 안 보입니다.')))
    elif ls:
        add('주의', '하품', '낮은 값 물량 비중은 %d개 겨울치뿐이라 우박과의 관계는 아직 못 봅니다.' % len(ls))

    # ---------- 매일 출발점 · 운영 성적 ----------
    m0 = next((m for m in out['markets'] if m['id'] == 'all'), None)
    nc = (m0 or {}).get('nowcast') or {}
    t = nc.get('test') or {}
    if t.get('n'):
        add('확인', '엔진', '출발점 검증(과거 수요일 시점 %d건): 기준 주 평균 오차 %s · 반쯤 옮김 %s · 최근 5거래일 %s → %s' % (
            t['n'], pct(t.get('0.0')), pct(t.get('0.5')), pct(t.get('1.0')),
            {0.0: '기준 주 그대로', 0.5: '반쯤 옮김', 1.0: '최근 5거래일로 옮김'}.get(nc.get('alpha'), '?') + (' (오늘 적용: ×%.3f)' % nc['factor'] if nc.get('applied') else ' (오늘은 새 거래일이 없어 그대로)')))
    tr = out.get('track') or {}
    sc = (tr.get('score') or {}).get('all') or {}
    if sc:
        add('확인', '운영', '실제로 매일 낸 예측의 성적(%s부터 %d번 실행): %s' % (tr.get('since'), tr.get('runs', 0),
            ', '.join('%s주 오차 %s·범위 안 %.0f%%(%d건)' % (h, pct(v['mape']), v['inBand'] * 100, v['n']) for h, v in sorted(sc.items(), key=lambda x: int(x[0])))))
    elif tr.get('runs'):
        add('주의', '운영', '매일 예측 기록 중(%s부터 %d번). 예측한 주가 지나야 채점됩니다.' % (tr.get('since'), tr['runs']))

    # ---------- 제언 ----------
    lv = [x['level'] for x in R]
    if any(x['area'] == '자료' and x['level'] != '확인' for x in R):
        add('제언', '할 일', 'run_all.bat 을 하루 한 번 실행하세요(작업 스케줄러에 등록하면 자동). 경락가가 다 쌓이기 전 정확도는 바뀝니다.')
    if wx.get('ok') and not wx.get('used'):
        add('제언', '할 일', '날씨는 아직 예측에 넣지 않았습니다(검증 통과 못 함). 자료가 쌓이면 매번 다시 검증해서 통과하면 자동으로 넣습니다.')
    if wx.get('ok') and wx.get('used'):
        add('제언', '할 일', '날씨 보정이 들어갔습니다. 보정 전 예측(pPrice)과 비교해 보고, 몇 달 실제 결과로 다시 확인하세요.')
    add('제언', '할 일', '실제 피해(쓰러짐·우박 멍)가 있었던 해와 지역을 기록해 두면, 관측소 숫자보다 정확한 신호로 쓸 수 있습니다.')
    add('제언', '할 일', '김장·설 수요, 대파 등 대체 품목 값은 아직 엔진에 없습니다. 오차가 큰 해가 이런 때인지 보고 넣을지 정합니다.')
    if '문제' in lv:
        R.insert(0, {'level': '문제', 'area': '요약', 'text': '믿기 어려운 결과가 있습니다. 아래 "문제" 항목부터 보세요.'})
    return R


def report_text(out):
    L = []
    L.append('쪽파 예측 점검 보고서  (생성 %s, 자료 %s까지)' % (out['generated'], out['lastData']))
    L.append('기준 가격: ' + out.get('note', ''))
    L.append('')
    L.append('== 점검 · 제언 ==')
    for x in out.get('review', []):
        L.append('[%s] (%s) %s' % (x['level'], x['area'], x['text']))
    L.append('')
    L.append('== 시장별 정확도 (미래를 모른다고 가정하고 한 주씩 되짚어 예측한 평균 오차) ==')
    L.append('%-10s %-12s %-11s %7s %7s %7s %7s %7s | %7s %7s %7s' % ('시장', '기준', '채점연도', '1주', '2주', '4주', '8주', '12주', '엔진평균', '그대로', '예년평균'))
    for m in out['markets']:
        a = m['accuracy']
        ty = m.get('testYears') or []
        L.append('%-10s %-12s %-11s %7s %7s %7s %7s %7s | %7s %7s %7s' % (
            m['label'], m.get('basis', ''), '%s~%s' % (ty[0], ty[-1]) if ty else '-',
            *[pct(a['tuned'][h]['mape']) for h in H_SHOW], pct(a['tuned']['avg']), pct(a['naive']['avg']), pct(a['clim']['avg'])))
    L.append('')
    for m in out['markets'][:1]:
        L.append('== %s 예측 (kg당 원) · 지금 %s원 (%s 주) ==' % (m['label'], format(m['last']['price'] or 0, ','), m['last']['week']))
        L.append('  %-7s %-10s %8s %15s %8s %10s %10s' % ('거리', '주', '예측', '80% 범위', '오를확률', '날씨 뺀', '5년 평균'))
        for p in m['forecast']:
            if p['h'] in (1, 2, 4, 8, 12):
                L.append('  %2d주 뒤  %-10s %8s %15s %8s %10s %10s' % (p['h'], p['week'], format(p['p'], ','),
                         '%s~%s' % (format(p['lo'], ','), format(p['hi'], ',')) if p['lo'] else '-',
                         '%.0f%%' % (p['up'] * 100) if p.get('up') is not None else '-',
                         format(p['pPrice'], ','), format(p['avg5'], ',') if p.get('avg5') else '-'))
        L.append('  (오를 확률 = 과거 채점 오차로 본, 그 주 가격이 지금보다 높을 확률. 5년 평균 = 최근 5년 같은 주 실제 경락가 평균)')
        L.append('  닮은 해: ' + ', '.join('%d(%+d주)' % (a['year'], a['shift']) for a in m['analogs']))
        L.append('')
    wx = out.get('weather') or {}
    if wx.get('ok'):
        L.append('== 산지 날씨 (%s, 가격 기준 %s) ==' % (wx['window'], wx.get('priceBasis')))
        L.append('산지 비중%s: %s' % (' (추측)' if wx['sharesGuessed'] else '', ', '.join('%s %.0f%%[%s]' % (s['plor'], s['share'] * 100, s['how']) for s in wx['shares'][:10]) or '-'))
        L.append('%-20s %8s %8s %6s' % ('지표(가중 평균)', '올해', '평년', 'z'))
        for x in wx['now']:
            L.append('%-20s %8s %8s %6s' % (x['name'], x['value'], x['normal'], x['z']))
        names = {f['k']: f['name'] for f in wx['features']}
        short = {f['k']: f.get('short', f['name']) for f in wx['features']}
        L.append('도별 올해 z점수(평년=0, ±1 넘으면 평년과 다름):')
        for p in wx.get('provinces', []):
            L.append('  %-4s ' % p['prov'] + '  '.join('%s %+.1f' % (short[k], v) for k, v in p['z'].items()))
        L.append('올해와 날씨가 닮은 해 → 그 뒤 가격 변화 (예년 평균: %s)' % ', '.join('%s주 %+.0f%%' % (h, v * 100) for h, v in wx['clim'].items()))
        for a in wx['analogs']:
            L.append('  %d (거리 %.2f): %s' % (a['year'], a['dist'], ', '.join('%s주 %+.0f%%' % (h, v * 100) for h, v in a['chg'].items())))
        L.append('검증(앞선 해만 보고 맞히기):')
        ov = wx.get('overall') or {}
        if ov.get('errClim') is not None:
            L.append('  합쳐서: 날씨 %s vs 예년 %s, 이긴 경우 %d/%d, 우연일 확률 %.1f%% → %s' % (pct(ov['errWx']), pct(ov['errClim']), ov['wins'], ov['n'], ov['p'] * 100, ov['why']))
        for h, v in wx['verdict'].items():
            L.append('  %s주: %s' % (h, ('날씨 %s vs 예년 %s, 이긴 해 %d/%d, 무작위로 고른 해가 이만큼 맞을 확률 %s → %s' % (pct(v['errWx']), pct(v['errClim']), v['wins'], v['n'], '-' if v.get('p') is None else '%.1f%%' % (v['p'] * 100), v['why'])) if v.get('errClim') is not None else v['why']))
        ls = (wx.get('lowShare') or {}).get('seasons') or {}
        if ls:
            L.append('하품 지표(겨울 10~3월, %s 비중): 겨울 | 전체 | 제주산 | 충남산 | 산지 우박 일수' % (wx['lowShare'].get('rule', '')))
            for s_, v in ls.items():
                f = (wx.get('byYear') or {}).get(s_) or {}
                L.append('  %s | %s | %s | %s | %s' % (s_, pct(v.get('all')), pct(v.get('제주')), pct(v.get('충남')), f.get('hail', '-')))
    else:
        L.append('== 산지 날씨 == ' + str(wx.get('why')))
    return '\n'.join(L) + '\n'
