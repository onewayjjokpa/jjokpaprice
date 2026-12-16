"""하품 지표: 경매 등급은 거의 다 '특'이라 쓸모가 없어서, 가격으로 하품을 봄.

정산 원자료(data/raw/*/날짜.csv.gz, 시장·법인·출하지·등급별 하루 합계)에서
깐쪽파 각 행의 kg당 가격이 그날 전체(kg 가중) 중앙값의 70% 미만이면 '낮은 값 물량'으로 셈.
겨울 시즌(10월~다음 해 3월)마다 낮은 값 물량 비중을 전체·산지(제주/충남)별로 냄.
"""
import csv, glob, gzip, io, os

LOW = 0.7


def region(p):
    p = (p or '').strip()
    if p.startswith('제주'):
        return '제주'
    if p.startswith(('충청남도', '충남', '대전', '세종')):
        return '충남'
    return '기타'


def wmedian(pairs):
    pairs = sorted(pairs)
    tot = sum(w for _, w in pairs)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= tot / 2:
            return v
    return None


def compute(data_dir):
    files = sorted(glob.glob(os.path.join(data_dir, 'raw', '*', '*.csv.gz')))
    seasons = {}
    days = 0
    for fn in files:
        d = os.path.basename(fn)[:10]
        m = int(d[5:7])
        if m not in (10, 11, 12, 1, 2, 3):
            continue
        try:
            rows = list(csv.DictReader(io.TextIOWrapper(gzip.open(fn), encoding='utf-8-sig')))
        except (OSError, EOFError, ValueError):
            continue
        lots = []
        for r in rows:
            if '깐' not in (r.get('gds_sclsf_nm') or '') or '쪽파' not in (r.get('gds_mclsf_nm') or ''):
                continue
            u = (r.get('unit_nm') or '').strip().lower()
            if u not in ('kg', '㎏', '', '.'):
                continue
            try:
                won, kg = float(r.get('totprc') or 0), float(r.get('unit_tot_qty') or 0)
            except ValueError:
                continue
            if kg <= 0 or won <= 0 or not (100 <= won / kg <= 200000):
                continue
            lots.append((won / kg, kg, region(r.get('plor_nm'))))
        if len(lots) < 3:
            continue
        med = wmedian([(p, k) for p, k, _ in lots])
        s = int(d[:4]) if m >= 10 else int(d[:4]) - 1
        a = seasons.setdefault(s, {'all': [0.0, 0.0], '제주': [0.0, 0.0], '충남': [0.0, 0.0], '기타': [0.0, 0.0]})
        for p, k, rg in lots:
            low = p < LOW * med
            for key in ('all', rg):
                a[key][0] += k * low
                a[key][1] += k
        days += 1
    out = {}
    for s, a in sorted(seasons.items()):
        out[str(s)] = {k: round(v[0] / v[1], 4) if v[1] > 0 else None for k, v in a.items()}
        out[str(s)]['kg'] = round(a['all'][1])
    return {'days': days, 'seasons': out, 'rule': '그날 kg 가중 중앙값의 %d%% 미만 가격 물량' % (LOW * 100)}
