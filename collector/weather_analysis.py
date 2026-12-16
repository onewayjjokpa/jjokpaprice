# 날씨 닮은 해 분석: python weather_analysis.py [충청가중 전북가중]  (전남=나머지)
import pandas as pd, numpy as np, sys, os, warnings
warnings.filterwarnings('ignore')
D=os.path.join(os.path.dirname(os.path.abspath(__file__)),'data')+os.sep
w=pd.read_csv(D+'weather_daily.csv',encoding='utf-8-sig',parse_dates=['date'])
REG={'충청':[129,133,177,232,235,236,238,239,127,131,221,226],
     '전북':[140,146,172,243,244,245,247,251,254],
     '전남':[156,165,168,170,174,175,252,258,259,260,261,262,266,268]}  # 흑산도 제외(섬)
WT={'충청':float(sys.argv[1]) if len(sys.argv)>1 else 1/3,'전북':float(sys.argv[2]) if len(sys.argv)>2 else 1/3}
WT['전남']=1-WT['충청']-WT['전북']
w['snow']=((w.new_snow_cm.fillna(0)>0)|w.phenomena.fillna('').str.contains('눈')).astype(int)
w['rain']=w.rain_mm.fillna(0)
def feats(Y):
    a,b=pd.Timestamp(Y,9,1),pd.Timestamp(Y,12,2)
    s=w[(w.date>=a)&(w.date<=b)]
    out={}
    for r,ids in REG.items():
        x=s[s.stn_id.isin(ids)]
        g=x.groupby('stn_id')
        nov=x[x.date.dt.month==11].groupby('stn_id')
        out[r]=dict(
          rain_SON=g.rain.sum().mean(),
          heavy=g.rain.apply(lambda v:(v>=50).sum()).mean(),
          rain_Nov=nov.rain.sum().mean(),
          hail=int((x.hail>0).groupby(x.date).any().sum()),
          snow_Nov=nov.snow.sum().mean(),
          ta_SON=x.avg_ta.mean(), ta_Nov=x[x.date.dt.month==11].avg_ta.mean(),
          sun_SON=g.sun_hr.sum().mean())
    return out
Ys=list(range(2010,2027))
F={Y:feats(Y) for Y in Ys}
keys=list(F[2010]['충청'])
tab=pd.DataFrame({Y:{k:sum(WT[r]*F[Y][r][k] for r in REG) for k in keys} for Y in Ys}).T
reg_tab={r:pd.DataFrame({Y:F[Y][r] for Y in Ys}).T for r in REG}
# 가격
k=pd.read_csv(D+'kamis_daily.csv',encoding='utf-8-sig',parse_dates=['date'])
p=k[(k.region=='전국평균')&(k.grade=='상품')].set_index('date').price_per_kg.sort_index()
def pm(a,b): v=p[(p.index>=a)&(p.index<=b)]; return v.mean() if len(v)>5 else np.nan
rows={}
for Y in Ys:
    now=pm(pd.Timestamp(Y,11,19),pd.Timestamp(Y,12,2))
    rows[Y]=dict(now=now,
      dec=np.log(pm(pd.Timestamp(Y,12,3),pd.Timestamp(Y,12,31))/now),
      jan=np.log(pm(pd.Timestamp(Y+1,1,1),pd.Timestamp(Y+1,1,31))/now),
      feb=np.log(pm(pd.Timestamp(Y+1,2,1),pd.Timestamp(Y+1,2,28))/now),
      sep_nov=np.log(now/pm(pd.Timestamp(Y,9,1),pd.Timestamp(Y,9,30))))
P=pd.DataFrame(rows).T
pd.set_option('display.width',200)
print('가중치',WT)
T=tab.join(P); print(T.round(2).to_string())
past=T.loc[2010:2025]
print('\n상관(스피어만), n=%d'%len(past))
print(past[keys].apply(lambda c:[c.corr(past[o],method='spearman') for o in ['dec','jan','feb','sep_nov']]).T.set_axis(['12월','1월','2월','(9→11월)'],axis=1).round(2).to_string())
# 날씨 닮은해 LOO
def zs(df,ref): m,s=ref.mean(),ref.std(); return (df-m)/s
use=['rain_SON','heavy','rain_Nov','hail','snow_Nov','ta_SON','ta_Nov','sun_SON']
res=[]
for Y in past.index:
    ref=past.drop(Y)
    Z=zs(ref[use],ref[use]); z=zs(T.loc[[Y],use],ref[use]).iloc[0]
    d=np.sqrt(((Z-z)**2).sum(1)).sort_values()
    an=d.index[:3]
    for o in ['dec','jan','feb']:
        res.append(dict(Y=Y,o=o,act=past.loc[Y,o],wx=ref.loc[an,o].mean(),clim=ref[o].mean()))
R=pd.DataFrame(res)
print('\nLOO 평균 절대오차(로그, ≈%):')
for o,g in R.groupby('o',sort=False):
    print(o,'날씨닮은해 %.1f%%  평년 %.1f%%'%(100*(g.act-g.wx).abs().mean(),100*(g.act-g.clim).abs().mean()), ' 날씨쪽이 나은 해 %d/%d'%(((g.act-g.wx).abs()<(g.act-g.clim).abs()).sum(),len(g)))
ref=past; Z=zs(ref[use],ref[use]); z=zs(T.loc[[2026],use],ref[use]).iloc[0]
d=np.sqrt(((Z-z)**2).sum(1)).sort_values()
print('\n2026 날씨 z점수:'); print(z.round(2).to_string())
print('\n2026과 날씨가 닮은 해:'); print(pd.concat([d.head(5).rename('거리'),past.loc[d.index[:5],['dec','jan','feb']].apply(np.exp)],axis=1).round(2).to_string())
for r in REG: print(r, reg_tab[r].loc[2026].round(1).to_dict())
