"""Collect open JOB-ALIO notices. API key comes only from environment."""
import json, os, re, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, unquote, urlsplit
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parent
ENDPOINT = 'https://apis.data.go.kr/1051000/recruitment/list'
KST = timezone(timedelta(hours=9))
RULES = [('설계·BIM', r'건축\s*설계|설계\s*관리|\bBIM\b'), ('부동산 개발·시행', r'부동산\s*개발|개발\s*사업|도시\s*개발|주택\s*사업'), ('건설사업관리(CM)', r'건설\s*사업\s*관리|건설\s*관리|공사\s*감독'), ('건축시공', r'건축\s*시공'), ('공무·견적', r'건축\s*공무|건축\s*견적'), ('시설·안전', r'시설\s*관리|시설\s*유지|건축\s*안전|건축물\s*관리|건설\s*안전'), ('건축 기술', r'건축|건설')]

def txt(v):
    if isinstance(v,list): return ' / '.join(txt(x) for x in v)
    return '' if v is None else str(v).strip()

def day(v):
    s=txt(v).replace('-','').replace('.','')
    try: return datetime.strptime(s,'%Y%m%d').date().isoformat()
    except ValueError: return ''

def request_page(key,page):
    params={'serviceKey':key,'resultType':'json','ongoingYn':'Y','pageNo':page,'numOfRows':100}
    url=ENDPOINT+'?'+urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(Request(url,headers={'Accept':'application/json','User-Agent':'architecture-jobs/3.0'}),timeout=45) as r:
                data=json.load(r)
            break
        except (HTTPError,URLError,TimeoutError,ValueError) as e:
            if attempt==2 or (isinstance(e,HTTPError) and e.code in (400,401,403)):
                raise RuntimeError(f'API 요청 실패: {type(e).__name__} {getattr(e,"code", "")}. 승인/키/요청주소 확인') from None
            time.sleep(2**attempt)
    if not isinstance(data,dict) or str(data.get('resultCode')) not in ('0','00','000','0000','200'):
        raise RuntimeError('API 응답 오류 또는 응답 구조 변경. 공공데이터포털에서 API 테스트를 확인하세요.')
    rows=data.get('result')
    if not isinstance(rows,list): raise RuntimeError('API result가 배열이 아닙니다.')
    try: total=int(data['totalCount'])
    except (KeyError,TypeError,ValueError): raise RuntimeError('API totalCount 확인 실패') from None
    return rows,total

def normalize(r,today):
    title=txt(r.get('recrutPbancTtl')); company=txt(r.get('instNm')); sn=txt(r.get('recrutPblntSn'))
    if not all((title,company,sn)) or not sn.isdigit(): return None
    deadline=day(r.get('pbancEndYmd'))
    if deadline and deadline<today: return None
    hire=txt(r.get('hireTypeNmLst')); entry=txt(r.get('recrutSeNm'))
    kinds=' '.join((title,hire,entry))
    if re.search(r'채용형|채용연계형|채용\s*연계',kinds): kind='채용형'
    elif re.search(r'인턴',kinds): kind='체험형' if '체험형' in kinds else '기타'
    elif '신입' in kinds: kind='신입'
    elif re.search(r'경력\s*무관|신입\s*/\s*경력|신입\s*및\s*경력',kinds): kind='경력무관'
    else: return None
    # Broad NCS construction notices are candidates, not verified architecture seats.
    body=' '.join((title,txt(r.get('ncsCdNmLst')),txt(r.get('aplyQlfcCn')),txt(r.get('prefCn')),txt(r.get('prefCondCn'))))
    matches=[(role, m.group(0)) for role,pattern in RULES if (m:=re.search(pattern,body,re.I))]
    if not matches: return None
    direct=bool(re.search(r'건축',title))
    keywords=list(dict.fromkeys([m for _,m in matches]+[hire,entry,'건축 직렬 원문 확인 필요' if not direct else '건축 관련 제목 확인']))
    return {'id':'alio-'+sn,'company':company,'title':title,'type':kind,'region':txt(r.get('workRgnNmLst')) or '원문 확인','url':'https://job.alio.go.kr/recruitview.do?idx='+sn,'sector':'공기업·공공기관','role':matches[0][0],'deadline':deadline,'start':day(r.get('pbancBgngYmd')),'keywords':[k for k in keywords if k],'source':'JOB-ALIO','qualification':txt(r.get('aplyQlfcCn')),'totalHeadcount':r.get('recrutNope'),'architectureConfirmed':False}

def collect():
    key=unquote(os.environ.get('ALIO_API_KEY','').strip())
    if not key: raise RuntimeError('ALIO_API_KEY Secret을 등록하세요.')
    today=datetime.now(KST).date().isoformat()
    found={}; page=1; seen=0; raw_ids=set()
    while page<=100:
        rows,total=request_page(key,page)
        if not rows:
            if seen<total: raise RuntimeError('페이지 누락 가능성: 기존 데이터 보존')
            break
        ids={txt(r.get('recrutPblntSn')) for r in rows if isinstance(r,dict)}
        if page>1 and ids and ids<=raw_ids: raise RuntimeError('반복 페이지 감지: 기존 데이터 보존')
        raw_ids.update(ids); seen+=len(rows)
        for r in rows:
            if not isinstance(r,dict): raise RuntimeError('잘못된 공고 형식')
            j=normalize(r,today)
            if j: found[j['id']]=j
        if seen>=total: break
        page+=1
        time.sleep(.25)
    else: raise RuntimeError('페이지 상한 초과: 기존 데이터 보존')
    watch=json.loads((ROOT/'watchlist.json').read_text(encoding='utf-8'))
    old=json.loads((ROOT/'jobs.json').read_text(encoding='utf-8'))
    new=set(found)-{j['id'] for j in old}
    ordered=sorted(found.values(),key=lambda j:(j['deadline'] or '9999',j['id']))
    output=ROOT/'jobs.json'; temp=output.with_suffix('.tmp')
    temp.write_text(json.dumps(ordered+watch,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); temp.replace(output)
    print(f'전체 조회 {seen}건 / 관련 후보 {len(found)}건 / 새 공고 {len(new)}건')
    for j in ordered:
        if j['id'] in new: print('NEW:',j['company'],j['title'])

if __name__=='__main__':
    try: collect()
    except Exception as e:
        # Never output raw request URLs or secret-containing response bodies.
        print('수집 실패:',str(e) if isinstance(e,RuntimeError) else type(e).__name__,file=sys.stderr); sys.exit(1)
