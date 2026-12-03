"""Collect open JOB-ALIO notices. API key comes only from environment."""
import json, os, re, sys, time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, unquote, urlsplit
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parent
ENDPOINT = 'https://apis.data.go.kr/1051000/recruitment/list'
CLEANEYE_ENDPOINT = 'https://apis.data.go.kr/B551982/openApiEmployInfo/openXmlEmployInfo'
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

def clean_text(value):
    v=txt(value)
    return '' if v.lower() in ('null','none','-') else v


class CleaneyeNoData(RuntimeError):
    pass


def cleaneye_rows(key, code):
    url=CLEANEYE_ENDPOINT+'?'+urlencode({'serviceKey':key,'sidoCd':code,'type':'xml'})
    for attempt in range(3):
        try:
            with urlopen(Request(url,headers={'Accept':'application/xml','User-Agent':'architecture-jobs/4.0'}),timeout=45) as response:
                root=ET.fromstring(response.read())
            break
        except (HTTPError,URLError,TimeoutError,ET.ParseError) as e:
            if attempt==2 or (isinstance(e,HTTPError) and e.code in (400,401,403)):
                raise RuntimeError(f'클린아이 {code}: 요청 실패 ({type(e).__name__} {getattr(e,"code", "")})') from None
            time.sleep(2**attempt)
    for node in root.iter():
        node.tag=node.tag.split('}')[-1]
    result=clean_text(root.findtext('.//resultCode'))
    if result in ('3','03','003','0003'):
        raise CleaneyeNoData(f'클린아이 {code}: 코드 3 (조회 데이터 없음 또는 지역코드 확인 필요)')
    if result not in ('0','00','000','0000'):
        safe=result if result.isdigit() and len(result)<8 else 'unknown'
        raise RuntimeError(f'클린아이 {code}: 응답 오류 코드 {safe}. 승인/키/지역코드 확인')
    body=root.find('.//openXmlEmployInfo-body')
    if body is None: raise RuntimeError(f'클린아이 {code}: 응답 body 없음')
    items=body.findall('.//item')
    total=clean_text(body.findtext('.//totalCount'))
    if total.isdigit() and int(total)>len(items):
        raise RuntimeError(f'클린아이 {code}: 응답 건수 불일치')
    if not items and body.find('items') is None and total!='0':
        raise RuntimeError(f'클린아이 {code}: items 구조 확인 필요')
    return [{child.tag:clean_text(''.join(child.itertext())) for child in item} for item in items]


def normalize_cleaneye(r,today):
    title=clean_text(r.get('ENT_TITLE')); company=clean_text(r.get('ENT_NAME')); sn=clean_text(r.get('NO'))
    if not (title and company and sn.isdigit()): return None
    deadline=day(r.get('PUB_END_DATE'))
    if deadline and deadline<today: return None
    status=clean_text(r.get('STATUS'))
    if re.search(r'마감|종료|취소|완료|합격자|결과',status): return None
    if not deadline and not re.search(r'모집중|접수중|공고중|예정',status.replace(' ','')): return None
    hire=clean_text(r.get('JOB_TYPE')); entry=clean_text(r.get('EMPLOY_GB')); position=clean_text(r.get('POSITION'))
    kinds=' '.join((title,hire,entry,position))
    if re.search(r'비상임|상임이사|임원|기관장|사장\s*공개모집|합격자|면접\s*결과',kinds): return None
    if re.search(r'채용형|채용연계형|채용\s*연계',kinds): kind='채용형'
    elif '인턴' in kinds: kind='체험형' if '체험' in kinds else '기타'
    elif re.search(r'경력\s*무관|신입\s*[+/·,및]\s*경력',kinds): kind='경력무관'
    elif '신입' in kinds: kind='신입'
    else: return None
    body=' '.join(clean_text(r.get(k)) for k in ('ENT_TITLE','ENT_RECRUIT','POSITION','DUTY_DETAIL','ENT_LICENSE1','ENT_LICENSE2','ENT_LICENSE3','ENT_LICENSE4'))
    matches=[(role,m.group(0)) for role,pattern in RULES if (m:=re.search(pattern,body,re.I))]
    if not matches: return None
    region=clean_text(r.get('SIDO_CD')) or clean_text(r.get('WORK_PLACE')) or '원문 확인'
    qualification=' / '.join(v for v in [clean_text(r.get(k)) for k in ('DUTY_DETAIL','ENT_LICENSE1','ENT_LICENSE2','ENT_LICENSE3','ENT_LICENSE4','SPECIAL_ITEM','ACCUSATION','JUDGE_METHOD')] if v)
    keywords=list(dict.fromkeys([m for _,m in matches]+[hire,entry,'건축 직렬 원문 확인 필요']))
    url=clean_text(r.get('URL'))
    try:
        u=urlsplit(url)
        valid=u.scheme=='https' and u.hostname=='job.cleaneye.go.kr'
    except ValueError: valid=False
    if not valid: url='https://job.cleaneye.go.kr/user/ypCareersData.do?idx='+sn
    return {'id':'cleaneye-'+sn,'company':company,'title':title,'type':kind,'region':region,'url':url,'sector':'공기업·공공기관','role':matches[0][0],'deadline':deadline,'start':day(r.get('PUB_DATE')),'keywords':[k for k in keywords if k],'source':'클린아이','qualification':qualification,'totalHeadcount':clean_text(r.get('EMPLOY_NUM')),'architectureConfirmed':False}


def collect_cleaneye(today, old):
    key=unquote(os.environ.get('CLEANEYE_API_KEY','').strip())
    if not key: raise RuntimeError('CLEANEYE_API_KEY Secret을 등록하세요.')
    # Candidate codes, not a verified official code list.
    codes=os.environ.get('CLEANEYE_SIDO_CODES','').split(',') if os.environ.get('CLEANEYE_SIDO_CODES') else [f'007{i:03d}' for i in range(1,18)]
    found={}; raw=0; successful=set(); unavailable={}
    for code in dict.fromkeys(c.strip() for c in codes if c.strip()):
        if not re.fullmatch(r'\d{6}',code): raise RuntimeError('클린아이 지역코드 형식 오류')
        try:
            rows=cleaneye_rows(key,code)
        except (CleaneyeNoData, RuntimeError) as e:
            unavailable[code]=str(e)
            print(f'::warning::{e} — 다음 지역 계속 조회', flush=True)
            continue
        raw+=len(rows); count=0
        for r in rows:
            j=normalize_cleaneye(r,today)
            if j:
                j['cleaneyeRegionCode']=code
                found[j['id']]=j; count+=1
        successful.add(code)
        print(f'클린아이 {code}: 조회 {len(rows)}건 / 후보 {count}건',flush=True)
        time.sleep(.25)
    if not successful:
        raise RuntimeError('클린아이 정상 응답 지역 0개: 기존 데이터 보존. 지역코드/키/서비스 상태 확인')
    fresh=len(found); preserved=0
    if unavailable:
        for j in old:
            if not str(j.get('id','')).startswith('cleaneye-') or j['id'] in found: continue
            if not j.get('deadline') or j['deadline']<today: continue
            if j.get('cleaneyeRegionCode') in successful: continue
            j=dict(j); j['stale']=True
            found[j['id']]=j; preserved+=1
    print(f'클린아이 합계: 조회 {raw}건 / 신규 조회 후보 {fresh}건 / 기존 보존 {preserved}건')
    print(f'클린아이 지역 상태: 정상 {len(successful)}개 / 미확인 {len(unavailable)}개 ({", ".join(unavailable) or "없음"})')
    return found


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
    print(f'JOB-ALIO: 조회 {seen}건 / 후보 {len(found)}건')
    old=json.loads((ROOT/'jobs.json').read_text(encoding='utf-8'))
    local=collect_cleaneye(today, old)
    found.update(local)
    watch=json.loads((ROOT/'watchlist.json').read_text(encoding='utf-8'))
    new=set(found)-{j['id'] for j in old}
    ordered=sorted(found.values(),key=lambda j:(j['deadline'] or '9999',j['id']))
    output=ROOT/'jobs.json'; temp=output.with_suffix('.tmp')
    temp.write_text(json.dumps(ordered+watch,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); temp.replace(output)
    print(f'통합 관련 후보 {len(found)}건 / 새 공고 {len(new)}건')
    for j in ordered:
        if j['id'] in new: print('NEW:',j['company'],j['title'])

if __name__=='__main__':
    try: collect()
    except Exception as e:
        # Never output raw request URLs or secret-containing response bodies.
        print('수집 실패:',str(e) if isinstance(e,RuntimeError) else type(e).__name__,file=sys.stderr); sys.exit(1)
