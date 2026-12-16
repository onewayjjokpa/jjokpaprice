#!/usr/bin/env python3
"""한 번에 전부: 수집(경락가 정산·원천, KAMIS, 날씨) → 예측 엔진·검증 → 날씨 검증 → 자동 점검 보고서.

- 수집 4가지는 API·하루 한도가 서로 달라 동시에 돌림. 하나가 실패해도 나머지는 계속.
- 하루 한도에 걸리면 받은 데까지 저장하고, 다음 실행 때 이어서 받음.
- 전체 출력은 data/run_log.txt, 점검 결과는 data/report.txt, 앱용 결과는 data/results.json.
"""
import datetime as dt, json, os, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
PY = sys.executable
STEPS = [
    ('경락가-정산', [PY, '-u', 'collect.py', '--api', 'settle', '--out', 'data', '--raw']),
    ('경락가-원천', [PY, '-u', 'collect.py', '--api', 'origin', '--out', 'data']),
    ('KAMIS', [PY, '-u', 'kamis.py']),
    ('날씨', [PY, '-u', 'weather.py']),
]
CODES = {0: '완료', 2: '멈춤(하루 한도·키 문제 등 — 받은 데까지 저장, 다음 실행 때 이어서)', 3: '인터넷 오류(다음 실행 때 이어서)',
         4: '파일 저장 실패(엑셀 등에서 data 파일을 닫고 다시)'}


def main():
    for f in (sys.stdout, sys.stderr):   # 스케줄러·파일로 출력해도 한글·기호 때문에 멈추지 않게
        try:
            f.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    os.makedirs(DATA, exist_ok=True)
    log = open(os.path.join(DATA, 'run_log.txt'), 'w', encoding='utf-8-sig')
    lock = threading.Lock()
    env = dict(os.environ, PYTHONIOENCODING='utf-8')

    def say(s):
        with lock:
            print(s, flush=True)
            log.write(s + '\n'); log.flush()

    say('===== 쪽파 일괄 실행 %s =====' % dt.datetime.now().strftime('%Y-%m-%d %H:%M'))
    res = {}

    def run(name, cmd):
        t0 = time.time()
        try:
            p = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            for line in iter(p.stdout.readline, b''):
                say('[%s] %s' % (name, line.decode('utf-8', 'replace').rstrip()))
            rc = p.wait()
        except Exception as e:
            say('[%s] 실행 못 함: %s' % (name, e)); rc = -1
        res[name] = (rc, time.time() - t0)

    say('--- 1단계: 자료 수집 (4가지 동시) ---')
    th = [threading.Thread(target=run, args=s) for s in STEPS]
    try:
        for t in th:
            t.start()
        for t in th:
            t.join()
    except KeyboardInterrupt:
        say('중지 요청 — 각 수집기가 받은 데까지 저장하고 끝납니다.')
        for t in th:
            t.join()
    say('--- 2단계: 예측 엔진 · 정확도 검증 · 날씨 검증 · 점검 (몇 분) ---')
    run('엔진', [PY, '-u', 'pipeline.py'])

    # GitHub 자동 업로드: setup_auto.bat 으로 만든 publish 폴더(저장소 복제본)가 있으면 results.json 만 올림
    pub = os.path.join(HERE, 'publish')
    rj0 = os.path.join(DATA, 'results.json')
    if res.get('엔진', (1,))[0] == 0 and os.path.isdir(os.path.join(pub, '.git')) and os.path.exists(rj0):
        import shutil
        os.makedirs(os.path.join(pub, 'data'), exist_ok=True)
        shutil.copyfile(rj0, os.path.join(pub, 'data', 'results.json'))
        for extra in ('forecast_log.csv', 'report.txt'):
            if os.path.exists(os.path.join(DATA, extra)):
                shutil.copyfile(os.path.join(DATA, extra), os.path.join(pub, 'data', extra))
        t0 = time.time()
        ok = True
        for cmd in (['git', 'add', 'data'],
                    ['git', '-c', 'user.name=jjokpa-pc', '-c', 'user.email=jjokpa-pc@users.noreply.github.com',
                     'commit', '-m', 'results ' + dt.datetime.now().strftime('%Y-%m-%d %H:%M')],
                    ['git', 'reset', '-q', '--hard'],
                    ['git', '-c', 'user.name=jjokpa-pc', '-c', 'user.email=jjokpa-pc@users.noreply.github.com',
                     'pull', '--rebase', '-X', 'theirs', 'origin', 'main'],
                    ['git', 'push', '-u', 'origin', 'HEAD']):
            p = subprocess.run(cmd, cwd=pub, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            out = p.stdout.decode('utf-8', 'replace').strip()
            if out:
                say('[업로드] ' + out.splitlines()[-1])
            if p.returncode != 0 and 'commit' not in cmd and 'pull' not in cmd and 'reset' not in cmd:   # 바뀐 게 없으면 commit 실패, 빈 저장소면 pull 실패 — 정상
                ok = False
                break
        res['업로드'] = (0 if ok else 5, time.time() - t0)
        CODES[5] = '실패 — 인터넷·GitHub 로그인 확인(run_log.txt). 폰은 이전 결과를 계속 보여 줌'

    say('')
    say('===== 결과 요약 =====')
    for name, _ in STEPS + [('엔진', None)] + ([('업로드', None)] if '업로드' in res else []):
        rc, sec = res.get(name, (-1, 0))
        say('  %-8s %s (%.0f분)' % (name, CODES.get(rc, '실패(코드 %s) — run_log.txt 확인' % rc), sec / 60))
    rj = os.path.join(DATA, 'results.json')
    if res.get('엔진', (1,))[0] == 0 and os.path.exists(rj):
        R = json.load(open(rj, encoding='utf-8'))
        order = {'문제': 0, '주의': 1, '확인': 2, '제언': 3}
        say('')
        say('===== 자동 점검 (전체는 data\\report.txt) =====')
        for x in sorted(R.get('review', []), key=lambda x: order.get(x['level'], 9)):
            say('  [%s] %s' % (x['level'], x['text']))
    log.close()
    sys.exit(0 if res.get('엔진', (1,))[0] == 0 else 1)


if __name__ == '__main__':
    main()
