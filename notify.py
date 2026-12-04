"""Send notifications to all opted-in push subscribers of this app."""
import json, os, sys, uuid
from datetime import datetime, timezone, timedelta, date
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'push-state.json'
APP_ID = 'baef5047-d8db-45f1-9442-2ac0c4998bd1'
SITE = 'https://dyddbs3962-cloud.github.io/architecture-jobs/'
KST = timezone(timedelta(hours=9))


def save(state):
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    tmp.replace(STATE)


def active_jobs(rows, today):
    out = {}
    for j in rows:
        jid = str(j.get('id', ''))
        if not jid.startswith(('alio-', 'cleaneye-')) or j.get('watch') or j.get('demo') or j.get('stale'):
            continue
        try:
            deadline = date.fromisoformat(j['deadline'])
            if deadline < today: continue
        except (ValueError, KeyError, TypeError):
            deadline = None
        out[jid] = (j, deadline)
    return out


def send(key, title, body, event):
    payload = {'app_id': APP_ID, 'included_segments': ['Total Subscriptions'],
               'target_channel': 'push', 'headings': {'en': title}, 'contents': {'en': body},
               'url': SITE, 'idempotency_key': str(uuid.uuid5(uuid.NAMESPACE_URL, APP_ID+'|all-web-subscribers|'+event)), 'ttl': 86400}
    req = Request('https://api.onesignal.com/notifications?c=push', data=json.dumps(payload).encode(),
                  headers={'Authorization': 'Key '+key, 'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(req, timeout=30) as r: response = json.load(r)
    except HTTPError as e: raise RuntimeError(f'OneSignal HTTP {e.code}: 키·앱·구독 상태 확인') from None
    except Exception: raise RuntimeError('OneSignal 연결 또는 응답 오류') from None
    errors = response.get('errors')
    if not response.get('id'):
        # Print only recognized diagnostic categories, never raw responses or subscriber identifiers.
        message = str(errors).lower()
        if 'segment' in message:
            reason = '세그먼트 이름 또는 설정 오류: Total Subscriptions 확인'
        elif 'not subscribed' in message or 'no subscribers' in message or 'no recipients' in message:
            reason = '수신 가능한 구독자 없음: Users & subscriptions의 구독 상태 확인'
        else:
            reason = '알림 생성 실패: OneSignal 발송 대상 또는 설정 확인'
        raise RuntimeError(reason)
    if errors:
        print('경고: OneSignal 알림 생성 완료, 일부 대상 제외 가능. 관리자 페이지에서 결과 확인')
    print('OneSignal 발송 요청 접수:', title)


def summary(items):
    names = [f"{j.get('company','')} {j.get('title','')}" for j in items[:2]]
    text = ' / '.join(names)
    if len(text)>150: text=text[:147]+'…'
    if len(items)>2: text+=f' 외 {len(items)-2}건'
    return text


def main():
    key=os.environ.get('ONESIGNAL_API_KEY','').strip()
    test=os.environ.get('PUSH_TEST','').lower()=='true'
    if not key:
        if test: raise RuntimeError('ONESIGNAL_API_KEY를 등록하세요.')
        print('푸시 미설정: API Key 등록 전까지 발송 생략');return
    today=datetime.now(KST).date()
    jobs=active_jobs(json.loads((ROOT/'jobs.json').read_text(encoding='utf-8')),today)
    # First run is a baseline, so existing postings do not flood the phone.
    if STATE.exists(): state=json.loads(STATE.read_text(encoding='utf-8'))
    else:
        state={'seen':sorted(jobs),'reminders':[]};save(state)
        print('최초 기준 공고 저장:', len(jobs))
    if test:
        send(key,'건축 취뽀 · 테스트 알림','전체 구독자 연결 테스트입니다. 이 알림이 보이면 수신이 정상입니다.', 'test:'+os.environ.get('GITHUB_RUN_ID',str(uuid.uuid4())))
        return
    seen=set(state['seen']); reminders=set(state['reminders'])
    new=sorted(set(jobs)-seen)
    if new:
        send(key,f'건축 관련 신규 후보 {len(new)}건',summary([jobs[i][0] for i in new]),'new:'+','.join(new))
        seen.update(new);state['seen']=sorted(seen);save(state)
    # Each milestone is sent once per posting and deadline, at the first successful hourly run on that KST date.
    for d in (7,3,1):
        due=[]
        for jid,(j,deadline) in jobs.items():
            if deadline and (deadline-today).days==d:
                mark=f'{jid}|{deadline}|{d}'
                if mark not in reminders: due.append((mark,j))
        if due:
            due.sort(key=lambda x:x[0]); marks=[m for m,_ in due]
            send(key,f'채용 마감 D-{d} · {len(due)}건',summary([j for _,j in due]),'deadline:'+','.join(marks))
            reminders.update(marks);state['reminders']=sorted(reminders);save(state)
    print('푸시 확인 완료: 새 공고',len(new),'건')

if __name__=='__main__':
    try: main()
    except Exception as e:
        print('푸시 오류:',str(e) if isinstance(e,RuntimeError) else type(e).__name__,file=sys.stderr);sys.exit(1)
