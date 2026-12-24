import os, tempfile, subprocess, uuid, secrets, json
from pathlib import Path
from typing import Optional
import httpx
from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response, FileResponse
from starlette.background import BackgroundTask
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from urllib.parse import urlencode

BASE = Path(__file__).parent

def cleanup_files(*paths):
    for path in paths:
        try: Path(path).unlink(missing_ok=True)
        except OSError: pass

load_dotenv(BASE / '.env')
app = FastAPI(title='AMAN AI Studio API', version='1.2.0')
allowed_origins=[x.strip() for x in os.getenv('CORS_ORIGINS','').split(',') if x.strip()]
if allowed_origins:
    app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=False, allow_methods=['GET','POST'], allow_headers=['Content-Type'])
YOUTUBE_TOKEN_FILE = Path(os.getenv('YOUTUBE_TOKEN_FILE', '/data/youtube_token.json'))
YOUTUBE_STATE = None
YOUTUBE_SCOPES = ['https://www.googleapis.com/auth/youtube.upload']

@app.get('/', response_class=HTMLResponse)
async def home():
    return (BASE / 'index.html').read_text(encoding='utf-8')

class ResearchRequest(BaseModel):
    query: str
    max_results: int = 10

@app.get('/api/health')
async def health():
    try:
        ffmpeg_ok = subprocess.run(['ffmpeg','-version'],capture_output=True,timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ffmpeg_ok = False
    return {'status':'ok','research_configured':bool(os.getenv('TAVILY_API_KEY') or os.getenv('BRAVE_SEARCH_API_KEY')),
            'llm_configured':bool(os.getenv('GEMINI_API_KEY')), 'image_configured':bool(os.getenv('HF_TOKEN')),
            'ffmpeg_available':ffmpeg_ok}

@app.post('/api/research')
async def research(req: ResearchRequest):
    q=req.query.strip()
    if not q: raise HTTPException(400,'Search query is required')
    tavily=os.getenv('TAVILY_API_KEY'); brave=os.getenv('BRAVE_SEARCH_API_KEY')
    async with httpx.AsyncClient(timeout=35) as client:
        if tavily:
            r=await client.post('https://api.tavily.com/search',json={'api_key':tavily,'query':q,'search_depth':'advanced','max_results':max(1,min(req.max_results,20)),'include_answer':True})
            if r.status_code>=400: raise HTTPException(502,'Tavily search failed: '+r.text[:300])
            d=r.json(); return {'provider':'Tavily','query':q,'answer':d.get('answer'),'results':[{'title':x.get('title'),'url':x.get('url'),'content':x.get('content'),'score':x.get('score')} for x in d.get('results',[])]}
        if brave:
            r=await client.get('https://api.search.brave.com/res/v1/web/search',params={'q':q,'count':max(1,min(req.max_results,20))},headers={'X-Subscription-Token':brave,'Accept':'application/json'})
            if r.status_code>=400: raise HTTPException(502,'Brave search failed: '+r.text[:300])
            d=r.json(); return {'provider':'Brave Search','query':q,'answer':None,'results':[{'title':x.get('title'),'url':x.get('url'),'content':x.get('description'),'score':None} for x in d.get('web',{}).get('results',[])]}
    raise HTTPException(503,'Live research is not configured. Add TAVILY_API_KEY or BRAVE_SEARCH_API_KEY to .env.')


class RankingRequest(BaseModel):
    query: str
    count: int = 10
    metric: str = 'most popular / best performing'
    language: str = 'English'

async def web_search(query: str, count: int = 10):
    tavily=os.getenv('TAVILY_API_KEY'); brave=os.getenv('BRAVE_SEARCH_API_KEY')
    async with httpx.AsyncClient(timeout=40) as client:
        if tavily:
            r=await client.post('https://api.tavily.com/search',json={'api_key':tavily,'query':query,'search_depth':'advanced','max_results':max(5,min(count,20)),'include_answer':True})
            if r.status_code>=400: raise HTTPException(502,'Tavily search failed: '+r.text[:300])
            d=r.json()
            return {'provider':'Tavily','answer':d.get('answer'),'results':[{'title':x.get('title'),'url':x.get('url'),'content':x.get('content')} for x in d.get('results',[])]}
        if brave:
            r=await client.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':max(5,min(count,20))},headers={'X-Subscription-Token':brave,'Accept':'application/json'})
            if r.status_code>=400: raise HTTPException(502,'Brave search failed: '+r.text[:300])
            d=r.json()
            return {'provider':'Brave Search','answer':None,'results':[{'title':x.get('title'),'url':x.get('url'),'content':x.get('description')} for x in d.get('web',{}).get('results',[])]}
    raise HTTPException(503,'Add TAVILY_API_KEY or BRAVE_SEARCH_API_KEY for live research.')

async def gemini_json(prompt: str):
    key=os.getenv('GEMINI_API_KEY')
    if not key: raise HTTPException(503,'Add GEMINI_API_KEY to enable AI ranking generation.')
    model=os.getenv('GEMINI_MODEL','gemini-2.5-flash')
    url=f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
    async with httpx.AsyncClient(timeout=90) as client:
        r=await client.post(url,params={'key':key},json={'contents':[{'parts':[{'text':prompt}]}],
            'generationConfig':{'responseMimeType':'application/json','temperature':0.2}})
    if r.status_code>=400: raise HTTPException(502,'Gemini request failed: '+r.text[:500])
    try:
        raw=r.json()['candidates'][0]['content']['parts'][0]['text']
        return json.loads(raw)
    except (KeyError,IndexError,TypeError,ValueError):
        raise HTTPException(502,'AI returned invalid structured ranking data. Please retry.')

@app.post('/api/ranking')
async def generate_ranking(req: RankingRequest):
    query=req.query.strip()
    if not query: raise HTTPException(400,'Ranking topic is required.')
    count=max(5,min(req.count,100))
    search=await web_search(f'{query} {req.metric} latest data official sources',20)
    sources=search.get('results',[])
    if not sources: raise HTTPException(502,'Search returned no sources. Try a more specific topic.')
    source_text='\n'.join(f"[{i+1}] {x.get('title','')} | {x.get('url','')} | {x.get('content','')}" for i,x in enumerate(sources))[:24000]
    prompt=("You are a careful research analyst. Create a draft ranking of exactly " + str(count) +
      " entries for: " + query + ". Ranking criterion: " + req.metric + ". Output language: " + req.language +
      ". Use ONLY supplied search evidence. Never invent facts, numbers, countries, dates or sources. If evidence is insufficient, return fewer entries rather than fabricate. Prefer primary/official sources and comparable metrics/time periods. Sort only when evidence supports order. Each item: name, country_flag (emoji or globe), value (short display text; use em dash if not evidenced), category, evidence_note, source_numbers (1-based source indexes), confidence (high/medium/low). Return JSON object with title, metric_label, items array and limitations. Never claim verified; this is a source-backed draft requiring human review.\n\nSEARCH EVIDENCE:\n" + source_text)
    result=await gemini_json(prompt)
    items=result.get('items',[])
    cleaned=[]
    for item in items[:count]:
        if not isinstance(item,dict) or not item.get('name'): continue
        nums=[n for n in item.get('source_numbers',[]) if isinstance(n,int) and 1<=n<=len(sources)]
        cleaned.append({'name':str(item.get('name',''))[:100],'country_flag':str(item.get('country_flag','🌍'))[:8],
          'value':str(item.get('value','—'))[:30],'category':str(item.get('category','Other'))[:40],
          'evidence_note':str(item.get('evidence_note',''))[:500],'source_numbers':nums,
          'confidence':item.get('confidence','low') if item.get('confidence') in ('high','medium','low') else 'low'})
    return {'provider':search['provider'],'query':query,'title':result.get('title',query),
      'metric_label':result.get('metric_label',req.metric),'items':cleaned,'limitations':result.get('limitations','Review all entries and sources before publishing.'),
      'sources':sources}



class ScriptRequest(BaseModel):
    title: str
    language: str = 'English'
    items: list[dict] = []

@app.post('/api/script')
async def generate_script(req: ScriptRequest):
    if not os.getenv('GEMINI_API_KEY'):
        raise HTTPException(503,'Add GEMINI_API_KEY to enable AI narration writing.')
    compact=[]
    for item in req.items[:100]:
        compact.append({k:str(item.get(k,''))[:160] for k in ('name','value','country_flag','category')})
    prompt=('Write a polished, engaging YouTube ranking-video narration in '+req.language+
      '. Title: '+req.title+'. Cover every item in the given order, introduce the ranking criterion carefully, do not invent facts, do not imply unsupported values are verified, and end with a concise call to action. Return only the narration text. Items: '+json.dumps(compact,ensure_ascii=False))
    model=os.getenv('GEMINI_MODEL','gemini-2.5-flash')
    async with httpx.AsyncClient(timeout=90) as client:
        r=await client.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',params={'key':os.getenv('GEMINI_API_KEY')},json={'contents':[{'parts':[{'text':prompt}]}],'generationConfig':{'temperature':0.5}})
    if r.status_code>=400: raise HTTPException(502,'Gemini script generation failed: '+r.text[:400])
    try: script=r.json()['candidates'][0]['content']['parts'][0]['text']
    except (KeyError,IndexError,TypeError): raise HTTPException(502,'AI did not return a narration script.')
    return {'script':script}


class ImageRequest(BaseModel):
    prompt: str
    model: Optional[str] = 'black-forest-labs/FLUX.1-schnell'

@app.post('/api/image')
async def image(req: ImageRequest):
    token=os.getenv('HF_TOKEN')
    if not token: raise HTTPException(503,'AI image generation is not configured. Add HF_TOKEN to .env.')
    prompt=req.prompt.strip()
    if not prompt: raise HTTPException(400,'Prompt is required')
    model=req.model or 'black-forest-labs/FLUX.1-schnell'
    url='https://router.huggingface.co/hf-inference/models/'+model
    async with httpx.AsyncClient(timeout=180) as client:
        r=await client.post(url,headers={'Authorization':'Bearer '+token,'Accept':'image/png'},json={'inputs':prompt})
    if r.status_code>=400: raise HTTPException(502,'Hugging Face image generation failed: '+r.text[:500])
    if not r.headers.get('content-type','').startswith('image/'): raise HTTPException(502,'Image provider returned a non-image response')
    return Response(r.content,media_type=r.headers.get('content-type','image/png'),headers={'Content-Disposition':'attachment; filename=aman-ai-generated.png'})

@app.post('/api/render')
async def render(file: UploadFile=File(...), ratio: str=Form('wide')):
    if not file.filename: raise HTTPException(400,'Video file is required')
    if ratio not in ('wide','vertical'): raise HTTPException(400,'Invalid aspect ratio')
    suffix=Path(file.filename).suffix.lower()
    if suffix not in ('.webm','.mp4','.mov','.m4v'): suffix='.webm'
    job=uuid.uuid4().hex
    src=BASE/'tmp'/f'{job}-source{suffix}'; out=BASE/'tmp'/f'{job}-render.mp4'
    src.parent.mkdir(exist_ok=True)
    try:
        data=await file.read()
        if len(data)>250_000_000: raise HTTPException(413,'Video exceeds 250 MB free-hosting limit')
        src.write_bytes(data)
        vf='scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2' if ratio=='vertical' else 'scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2'
        cmd=['ffmpeg','-y','-i',str(src),'-vf',vf,'-c:v','libx264','-preset','veryfast','-crf','21','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(out)]
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=3600)
        if p.returncode: raise HTTPException(500,'FFmpeg render failed: '+p.stderr[-1200:])
        return FileResponse(out,media_type='video/mp4',filename='AMAN_AI_Professional_Render.mp4',background=BackgroundTask(cleanup_files, src, out))
    except HTTPException:
        cleanup_files(src, out)
        raise
    except subprocess.TimeoutExpired:
        cleanup_files(src, out)
        raise HTTPException(504,'Rendering timed out')
    except Exception:
        cleanup_files(src, out)
        raise

@app.get('/api/youtube/status')
async def youtube_status():
    return {'configured':bool(os.getenv('YOUTUBE_CLIENT_ID') and os.getenv('YOUTUBE_CLIENT_SECRET') and os.getenv('YOUTUBE_REDIRECT_URI')),
            'connected':YOUTUBE_TOKEN_FILE.exists()}

@app.get('/api/youtube/auth-url')
async def youtube_auth_url():
    global YOUTUBE_STATE
    cid=os.getenv('YOUTUBE_CLIENT_ID'); redirect=os.getenv('YOUTUBE_REDIRECT_URI')
    if not cid or not os.getenv('YOUTUBE_CLIENT_SECRET') or not redirect:
        raise HTTPException(503,'Add YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REDIRECT_URI in hosting secrets.')
    YOUTUBE_STATE=secrets.token_urlsafe(32)
    params={'client_id':cid,'redirect_uri':redirect,'response_type':'code','scope':' '.join(YOUTUBE_SCOPES),
            'access_type':'offline','prompt':'consent','include_granted_scopes':'true','state':YOUTUBE_STATE}
    from fastapi.responses import RedirectResponse
    return RedirectResponse('https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(params))

@app.get('/api/youtube/callback')
async def youtube_callback(code: str='', state: str='', error: str=''):
    global YOUTUBE_STATE
    if error: raise HTTPException(400,'Google authorization cancelled: '+error)
    if not YOUTUBE_STATE or not secrets.compare_digest(state,YOUTUBE_STATE):
        raise HTTPException(400,'OAuth state check failed. Start the YouTube connection again.')
    YOUTUBE_STATE=None
    async with httpx.AsyncClient(timeout=30) as client:
        r=await client.post('https://oauth2.googleapis.com/token',data={'code':code,'client_id':os.getenv('YOUTUBE_CLIENT_ID'),
          'client_secret':os.getenv('YOUTUBE_CLIENT_SECRET'),'redirect_uri':os.getenv('YOUTUBE_REDIRECT_URI'),
          'grant_type':'authorization_code'})
    if r.status_code>=400: raise HTTPException(502,'Google token exchange failed: '+r.text[:400])
    token=r.json(); YOUTUBE_TOKEN_FILE.parent.mkdir(parents=True,exist_ok=True)
    YOUTUBE_TOKEN_FILE.write_text(json.dumps(token),encoding='utf-8')
    from fastapi.responses import HTMLResponse
    return HTMLResponse('<h2>AMAN AI: YouTube connected</h2><p>You can return to the AMAN AI tab and upload a rendered MP4.</p>')

@app.post('/api/youtube/upload')
async def youtube_upload(file: UploadFile=File(...), title: str=Form(...), description: str=Form(''), privacy: str=Form('private')):
    if privacy not in ('private','unlisted','public'): raise HTTPException(400,'Invalid privacy setting')
    if not YOUTUBE_TOKEN_FILE.exists(): raise HTTPException(401,'Connect your YouTube account first.')
    suffix=Path(file.filename or 'video.mp4').suffix.lower()
    if suffix not in ('.mp4','.mov','.m4v','.webm'): raise HTTPException(400,'Upload an MP4, MOV, M4V or WebM video.')
    tmp=BASE/'tmp'/f'youtube-{uuid.uuid4().hex}{suffix}'; tmp.parent.mkdir(exist_ok=True)
    try:
        content=await file.read()
        if not content or len(content)>2_000_000_000: raise HTTPException(413,'Video is empty or exceeds 2 GB.')
        tmp.write_bytes(content)
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request as GoogleRequest
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        token=json.loads(YOUTUBE_TOKEN_FILE.read_text(encoding='utf-8'))
        creds=Credentials(token.get('access_token'),refresh_token=token.get('refresh_token'),
          token_uri='https://oauth2.googleapis.com/token',client_id=os.getenv('YOUTUBE_CLIENT_ID'),
          client_secret=os.getenv('YOUTUBE_CLIENT_SECRET'),scopes=YOUTUBE_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(GoogleRequest())
            YOUTUBE_TOKEN_FILE.write_text(json.dumps({'access_token':creds.token,'refresh_token':creds.refresh_token,
              'token_type':'Bearer','expires_in':3600}),encoding='utf-8')
        youtube=build('youtube','v3',credentials=creds,cache_discovery=False)
        request=youtube.videos().insert(part='snippet,status',body={'snippet':{'title':title[:100], 'description':description[:5000]},
          'status':{'privacyStatus':privacy}},media_body=MediaFileUpload(str(tmp),chunksize=8*1024*1024,resumable=True))
        response=request.execute()
        return {'status':'uploaded','video_id':response.get('id'),'url':'https://www.youtube.com/watch?v='+response.get('id',''), 'privacy':privacy}
    except HTTPException: raise
    except Exception as e: raise HTTPException(502,'YouTube upload failed: '+str(e)[:500])
    finally: tmp.unlink(missing_ok=True)

@app.get('/api/config-status')
async def config_status():
    return {'research':bool(os.getenv('TAVILY_API_KEY') or os.getenv('BRAVE_SEARCH_API_KEY')),
            'image_generation':bool(os.getenv('HF_TOKEN')),'ai_ranking':bool(os.getenv('GEMINI_API_KEY') and (os.getenv('TAVILY_API_KEY') or os.getenv('BRAVE_SEARCH_API_KEY'))),'video_rendering':True,
            'youtube_configured':bool(os.getenv('YOUTUBE_CLIENT_ID') and os.getenv('YOUTUBE_CLIENT_SECRET') and os.getenv('YOUTUBE_REDIRECT_URI')),
            'youtube_connected':YOUTUBE_TOKEN_FILE.exists()}
