# report_src.html 에 엔진을 넣어 한 파일짜리 report.html 을 만듦
import pathlib
here = pathlib.Path(__file__).parent
web = here.parent / 'web'
s = (here / 'report_src.html').read_text(encoding='utf-8')
s = s.replace('/*ENGINE*/', (web / 'engine.js').read_text(encoding='utf-8')).replace('/*DATA*/', (web / 'data.js').read_text(encoding='utf-8'))
(here / 'report.html').write_text(s, encoding='utf-8')
print('report.html', len(s))
