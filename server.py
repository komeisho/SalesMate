#!/usr/bin/env python3
"""SalesMate 后端 — AI 销售赋能平台"""

import os, json, subprocess, hashlib, time, uuid, asyncio
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel
import httpx

BASE = Path(__file__).parent
K_SKILL = Path.home() / '.workbuddy/skills/ima-skill'
IMA_SCRIPT = K_SKILL / 'ima_api.cjs'
DS_KEY = (Path.home() / '.deepseek_key').read_text().strip() if (Path.home() / '.deepseek_key').exists() else ''
DS_BASE = 'https://api.deepseek.com/v1'
DS_MODEL = 'deepseek-chat'

app = FastAPI(title='SalesMate')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

# ─── IMA helpers ────────────────────────────────────────
def _ima(api_path: str, body: dict = None) -> dict:
    """调用 IMA API
    ima_api.cjs 参数格式: node ima_api.cjs <apiPath> <body_json> <options_json>
    """
    opts = _ima_opts()
    body_json = json.dumps(body or {}, ensure_ascii=False)
    r = subprocess.run(
        ['node', str(IMA_SCRIPT), api_path, body_json, opts],
        cwd=K_SKILL, capture_output=True, text=True, timeout=30
    )
    if r.returncode != 0:
        raise HTTPException(500, f'IMA error: {r.stderr.strip()}')
    return json.loads(r.stdout)

def _ima_opts() -> str:
    """构建 IMA 认证参数"""
    cid = (Path.home() / '.config/ima/client_id').read_text().strip()
    akey = (Path.home() / '.config/ima/api_key').read_text().strip()
    return json.dumps({'clientId': cid, 'apiKey': akey})

# ─── Calendar helpers ────────────────────────────────────
def _get_calendar_events(days: int = 7) -> list:
    """通过 osascript 获取日历事件"""
    script = '''
    tell application "Calendar"
        set evList to {}
        set sDate to current date
        set sDate to sDate - (time of sDate)
        set eDate to sDate + ''' + str(days) + ''' * days
        repeat with c in every calendar
            try
                set evs to (every event of c whose start date >= sDate and start date <= eDate)
                repeat with e in evs
                    try
                        set evStart to start date of e
                        set startStr to (year of evStart as string) & "-" & text -2 thru -1 of ("0" & ((month of evStart) as integer as string)) & "-" & text -2 thru -1 of ("0" & (day of evStart as string))
                        set hr to text -2 thru -1 of ("0" & (hours of evStart as string)) & ":" & text -2 thru -1 of ("0" & (minutes of evStart as string))
                        set end of evList to summary of e & "|" & startStr & "|" & hr & "|" & (location of e)
                    end try
                end repeat
            end try
        end repeat
        if (count of evList) = 0 then return "EMPTY"
        set AppleScript's text item delimiters to "\\n"
        return evList as string
    end tell
    '''
    try:
        r = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=20)
        if r.returncode != 0 or not r.stdout.strip() or r.stdout.strip() == 'EMPTY':
            return []
        events = []
        for line in r.stdout.strip().split('\n'):
            if not line.strip(): continue
            parts = line.split('|')
            events.append({
                'title': parts[0].strip(),
                'date': parts[1].strip() if len(parts) > 1 else '',
                'time': parts[2].strip() if len(parts) > 2 else '',
                'location': parts[3].strip() if len(parts) > 3 else ''
            })
        return events
    except: return []

# ─── Reminders helpers ───────────────────────────────────
def _get_reminders() -> list:
    """获取待办：优先 remindctl，不可用则静默返回空"""
    try:
        r = subprocess.run(['remindctl', 'today', '--json'],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            return [{'id': d.get('id',''), 'title': d.get('title',''),
                     'due': d.get('dueDate',''), 'list': d.get('list',''),
                     'completed': d.get('completed',False)}
                    for d in (data if isinstance(data,list) else [])]
    except: pass
    return []  # 无权限时静默降级，前端展示提示

def _add_reminder(title: str, due: str = 'today') -> dict:
    raise HTTPException(500, '提醒事项功能需要系统授权：请在「系统设置→隐私与安全性→提醒事项」中允许 Terminal')

def _complete_reminder(rid) -> dict:
    r = subprocess.run(['remindctl', 'complete', str(rid), '--json'],
                       capture_output=True, text=True, timeout=10)
    if r.returncode != 0: raise HTTPException(500, r.stderr.strip())
    return json.loads(r.stdout)

# ─── DeepSeek helpers ────────────────────────────────────
async def _ds_chat(messages: list, max_tokens=2000, temp=0.7, json_mode=False):
    """调用 DeepSeek API"""
    body = {'model': DS_MODEL, 'messages': messages, 'temperature': temp, 'max_tokens': max_tokens}
    if json_mode: body['response_format'] = {'type': 'json_object'}
    async with httpx.AsyncClient(timeout=90) as cli:
        r = await cli.post(f'{DS_BASE}/chat/completions',
            headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
            json=body)
        r.raise_for_status()
        return r.json()['choices'][0]['message']['content']

# ─── Models ──────────────────────────────────────────────
class ClientIntelReq(BaseModel):
    query: str

class NoteExtractReq(BaseModel):
    content: str

class RoleplayStartReq(BaseModel):
    scenario: str = '制造业高层约访'

class RoleplayMessageReq(BaseModel):
    session_id: str
    message: str

class RoleplayScoreReq(BaseModel):
    session_id: str
    scenario: str = '制造业高层约访'

class ImaNoteReq(BaseModel):
    title: str = ''
    content: str = ''
    note_id: str = ''
    action: str = 'create'  # create / append / list / search / get
    search_query: str = ''

class ReminderReq(BaseModel):
    title: str
    due: str = 'today'

# ─── Session store (in-memory, for roleplay) ─────────────
sessions: dict = {}

# ─── Routes ──────────────────────────────────────────────
@app.get('/')
async def index():
    return FileResponse(BASE / 'index.html')

@app.get('/api/health')
async def health():
    return {
        'status': 'ok',
        'ds_configured': bool(DS_KEY),
        'ima_configured': IMA_SCRIPT.exists(),
        'reminders_available': True,
        'calendar_available': True
    }

@app.post('/api/intel/client')
async def client_intel(req: ClientIntelReq):
    """DeepSeek 客户情报分析"""
    if not DS_KEY: raise HTTPException(503, 'DeepSeek key not configured')
    prompt = f"""你是顶级 B2B 销售情报分析师。基于用户提供的客户名称，生成详细的客户作战情报。
输出为 JSON（不要markdown代码块），格式：
{{
  "company": "公司名",
  "overview": "公司概况（100字内）",
  "pain_points": ["痛点1","痛点2","痛点3"],
  "decision_chain": [{{"role":"角色","concern":"关注点","power":"高/中/低"}}],
  "entry_points": ["切入点1","切入点2"],
  "suggested_script": "推荐开场话术（50字内）",
  "competitor_intel": "竞品信息（如有）",
  "risk_alerts": ["风险点1"]
}}

客户查询：{req.query}"""
    resp = await _ds_chat([{'role':'system','content':'你是顶级销售情报分析师，输出JSON。'},
                            {'role':'user','content':prompt}], max_tokens=1500, json_mode=True)
    try:
        return JSONResponse(json.loads(resp))
    except:
        return {'raw': resp}

@app.post('/api/notes/extract')
async def extract_notes(req: NoteExtractReq):
    """DeepSeek 从笔记中提取待办、客户信息、风险 + 公司简介"""
    if not DS_KEY: raise HTTPException(503, 'DeepSeek key not configured')
    prompt = f"""从以下销售笔记中提取关键信息，输出 JSON。注意：clients 中的公司名必须是你从笔记原文中识别到的真实公司/组织名称（不是泛化描述）。每个 client 需要包含一个 50 字以内的简短公司简介（基于你的知识生成）。

格式：
{{
  "todos": [{{"task":"待办描述","priority":"高/中/低","due":"建议时间"}}],
  "clients": [{{"name":"公司名（从原文识别）","key_info":"原文中提到的关键信息","company_intro":"50字以内的公司简介（基于你的知识）"}}],
  "risks": [{{"item":"风险描述","severity":"高/中/低"}}],
  "summary": "一句话总结（30字）"
}}

笔记内容：
{req.content}"""
    resp = await _ds_chat([{'role':'system','content':'你是销售助理，从笔记提取结构化信息，并为每个公司提供简短介绍。输出JSON。'},
                            {'role':'user','content':prompt}], max_tokens=1200, json_mode=True)
    try: return JSONResponse(json.loads(resp))
    except: return {'raw': resp}

# ─── Roleplay ────────────────────────────────────────────
ROLEPLAY_SCENARIOS = {
    '制造业高层约访': {
        'system': '你现在扮演华东医药的张总（销售VP），正在接听一位销售顾问的初次拜访电话。你性格直接但愿意倾听，当前痛点是销售团队规模跟不上业绩增长目标。你需要考察对方的专业度和方案匹配度。对话用中文，自然真实。',
        'opening': '喂，你好。你是之前约过的那位销售顾问吧？我只有15分钟，你直接说重点吧。'
    },
    '金融客户方案呈现': {
        'system': '你现在扮演某银行分行的王行长，正在听销售顾问的方案汇报。你关注ROI和落地可行性，对技术细节不太关心。你会在关键点上追问数据支撑。',
        'opening': '方案我大致看了。你们说能提升业绩28%，这个数据是怎么来的？有没有同行的实际案例？'
    }
}

@app.post('/api/roleplay/start')
async def roleplay_start(req: RoleplayStartReq):
    sc = ROLEPLAY_SCENARIOS.get(req.scenario, ROLEPLAY_SCENARIOS['制造业高层约访'])
    sid = str(uuid.uuid4())[:8]
    sessions[sid] = {
        'scenario': req.scenario,
        'history': [{'role':'system','content':sc['system']}],
        'started': time.time()
    }
    return {'session_id': sid, 'opening': sc['opening']}

@app.post('/api/roleplay/message')
async def roleplay_message(req: RoleplayMessageReq):
    if req.session_id not in sessions: raise HTTPException(404, 'Session not found')
    s = sessions[req.session_id]
    s['history'].append({'role':'user','content': f'[销售顾问]: {req.message}'})
    reply = await _ds_chat(s['history'], max_tokens=300)
    s['history'].append({'role':'assistant','content': reply})
    return {'reply': reply}

@app.post('/api/roleplay/score')
async def roleplay_score(req: RoleplayScoreReq):
    if req.session_id not in sessions: raise HTTPException(404, 'Session not found')
    s = sessions.pop(req.session_id)
    history_text = '\n'.join([f"{m['role']}: {m['content'][:200]}" for m in s['history'][1:]])
    prompt = f"""评估以下销售对话，输出JSON：
{{
  "score": 85,
  "strengths": ["优点1","优点2"],
  "improvements": ["改进点1","改进点2"],
  "better_script_example": "一句更好的话术示例",
  "overall": "总体评价（50字）"
}}
对话记录：
{history_text}"""
    resp = await _ds_chat([{'role':'system','content':'你是销售教练。输出JSON。'},
                            {'role':'user','content':prompt}], max_tokens=800, json_mode=True)
    try: return JSONResponse(json.loads(resp))
    except: return {'raw': resp}

# ─── IMA Notes ───────────────────────────────────────────
@app.post('/api/ima/notes')
async def ima_notes(req: ImaNoteReq):
    """IMA 笔记操作"""
    if req.action == 'list':
        r = _ima('openapi/note/v1/list_note',
                 {'folder_id': '', 'sort_type': 0, 'cursor': '', 'limit': 20})
        notes = []
        for item in r.get('data', {}).get('note_book_list', []):
            notes.append({
                'note_id': item.get('note_id', ''),
                'title': item.get('title', '无标题'),
                'summary': (item.get('summary', '') or '')[:100],
                'modified': item.get('modify_time', 0)
            })
        return {'notes': notes}

    elif req.action == 'search':
        r = _ima('openapi/note/v1/search_note',
                 {'search_type': 1, 'query_info': {'content': req.search_query}, 'start': 0, 'end': 20})
        notes = []
        for item in r.get('data', {}).get('search_note_infos', []):
            nb = item.get('note_book_info', {})
            notes.append({'note_id': nb.get('note_id',''), 'title': nb.get('title','无标题'),
                          'summary': (nb.get('summary','') or '')[:100]})
        return {'notes': notes}

    elif req.action == 'get':
        if not req.note_id: raise HTTPException(400, 'need note_id')
        r = _ima('openapi/note/v1/get_doc_content',
                 {'note_id': req.note_id, 'target_content_format': 0})
        return {'content': r.get('data', {}).get('content', '')}

    elif req.action == 'create':
        if not req.content: raise HTTPException(400, 'need content')
        title = req.title or f'销售笔记 {datetime.now().strftime("%m-%d %H:%M")}'
        md = f'# {title}\n\n{req.content}'
        md = md.encode('utf-8', 'ignore').decode('utf-8')
        r = _ima('openapi/note/v1/import_doc',
                 {'content_format': 1, 'content': md})
        return {'note_id': r.get('data', {}).get('note_id', '')}

    elif req.action == 'append':
        if not req.note_id or not req.content: raise HTTPException(400, 'need note_id and content')
        append_content = f'\n\n---\n{datetime.now().strftime("%Y-%m-%d %H:%M")}\n\n{req.content}'
        append_content = append_content.encode('utf-8', 'ignore').decode('utf-8')
        r = _ima('openapi/note/v1/append_doc',
                 {'note_id': req.note_id, 'content_format': 1, 'content': append_content})
        return {'ok': True}

    return {'ok': False, 'msg': f'unknown action: {req.action}'}

# ─── Calendar ────────────────────────────────────────────
@app.get('/api/calendar/today')
async def calendar_today():
    events = _get_calendar_events(7)
    return {'events': events}

# ─── Reminders ───────────────────────────────────────────
@app.get('/api/reminders')
async def get_reminders():
    return {'reminders': _get_reminders()}

@app.post('/api/reminders')
async def create_reminder(req: ReminderReq):
    r = _add_reminder(req.title, req.due)
    return {'ok': True, 'data': r}

@app.post('/api/reminders/{rid}/complete')
async def complete_reminder(rid):
    r = _complete_reminder(rid)
    return {'ok': True}

# ─── AI Daily Brief ──────────────────────────────────────
@app.get('/api/daily-brief')
async def daily_brief():
    """AI 今日简报"""
    if not DS_KEY: return {'brief': 'DeepSeek 未配置'}
    reminders = _get_reminders()
    events = _get_calendar_events(1)
    reminder_text = '; '.join([r.get('title','') for r in reminders[:5]])
    event_text = '; '.join([e.get('title','') for e in events[:5]])
    prompt = f"""作为销售指挥官的 AI 助理，根据今日日程生成简报（50字内，有紧迫感）：
待办：{reminder_text or '无'}
日历：{event_text or '无'}"""
    brief = await _ds_chat([{'role':'system','content':'你是销售指挥官AI助理，输出简洁有紧迫感。'},
                             {'role':'user','content':prompt}], max_tokens=120)
    return {'brief': brief}

if __name__ == '__main__':
    import uvicorn
    port = int(os.environ.get('PORT', '8766'))
    print(f'🚀 SalesMate @ http://localhost:{port}')
    print(f'   DeepSeek: {"✅" if DS_KEY else "❌"}')
    print(f'   IMA: {"✅" if IMA_SCRIPT.exists() else "❌"}')
    uvicorn.run(app, host='0.0.0.0', port=port, log_level='warning')
