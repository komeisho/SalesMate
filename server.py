#!/usr/bin/env python3
"""SalesMate 后端 — AI 销售赋能平台"""

import os, json, subprocess, hashlib, time, uuid, asyncio
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel
import httpx

BASE = Path(__file__).parent
DATA_DIR = BASE / 'data'
STORE_PATH = DATA_DIR / 'salesmate.json'
K_SKILL = Path.home() / '.workbuddy/skills/ima-skill'
IMA_SCRIPT = K_SKILL / 'ima_api.cjs'
DS_KEY = (Path.home() / '.deepseek_key').read_text().strip() if (Path.home() / '.deepseek_key').exists() else ''
DS_BASE = 'https://api.deepseek.com/v1'
DS_MODEL = 'deepseek-chat'

app = FastAPI(title='SalesMate')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

# ─── Local sales workspace ───────────────────────────────
PIPELINE_STAGES = ['新线索', '需求确认', '方案提交', '谈判', '成交']
ARCHIVE_STAGES = ['成交', '丢单']

def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()

def _empty_store() -> dict:
    return {
        'clients': [],
        'opportunities': [],
        'activities': [],
        'tasks': []
    }

def _load_store() -> dict:
    DATA_DIR.mkdir(exist_ok=True)
    if not STORE_PATH.exists():
        store = _seed_store()
        _save_store(store)
        return store
    try:
        data = json.loads(STORE_PATH.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        data = _empty_store()
    store = _empty_store()
    store.update({k: data.get(k, v) for k, v in store.items()})
    return store

def _save_store(store: dict) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    STORE_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding='utf-8')

def _seed_store() -> dict:
    ts = _now_iso()
    clients = [
        {'id': 'cli-huadong', 'name': '华东医药', 'industry': '制药', 'summary': '团队扩张中，关注销售管理效率。', 'created_at': ts, 'updated_at': ts},
        {'id': 'cli-zoomlion', 'name': '中联重科', 'industry': '工程机械', 'summary': '需要验证跨区域销售协同。', 'created_at': ts, 'updated_at': ts},
        {'id': 'cli-bank', 'name': '某国有银行', 'industry': '金融', 'summary': '关注 ROI、合规和落地可行性。', 'created_at': ts, 'updated_at': ts}
    ]
    opportunities = [
        {'id': 'opp-huadong', 'client_id': 'cli-huadong', 'client_name': '华东医药', 'stage': '新线索', 'amount': 320000, 'next_action': '周五前发送销售团队扩张方案', 'next_due': '本周五', 'risk': '未确认预算和决策链', 'updated_at': ts},
        {'id': 'opp-zoomlion', 'client_id': 'cli-zoomlion', 'client_name': '中联重科', 'stage': '需求确认', 'amount': 1200000, 'next_action': '补充跨区域协同案例', 'next_due': '今天', 'risk': '需求确认超过 7 天可能降温', 'updated_at': ts},
        {'id': 'opp-bank', 'client_id': 'cli-bank', 'client_name': '某国有银行', 'stage': '谈判', 'amount': 2100000, 'next_action': '准备 ROI 和同业案例', 'next_due': '本周', 'risk': '数据支撑不足会影响签约', 'updated_at': ts}
    ]
    tasks = [
        {'id': 'tsk-huadong-plan', 'title': '给华东医药发送初版方案', 'client_id': 'cli-huadong', 'opportunity_id': 'opp-huadong', 'priority': '高', 'due': '本周五', 'done': False, 'source': 'seed', 'created_at': ts},
        {'id': 'tsk-bank-roi', 'title': '补充银行客户 ROI 测算页', 'client_id': 'cli-bank', 'opportunity_id': 'opp-bank', 'priority': '高', 'due': '本周', 'done': False, 'source': 'seed', 'created_at': ts}
    ]
    return {'clients': clients, 'opportunities': opportunities, 'activities': [], 'tasks': tasks}

def _slug(prefix: str) -> str:
    return f'{prefix}-{uuid.uuid4().hex[:8]}'

def _find_client(store: dict, name: str) -> Optional[dict]:
    clean = (name or '').strip()
    if not clean:
        return None
    for client in store['clients']:
        if client.get('name') == clean:
            return client
    return None

def _find_open_opportunity(store: dict, client_id: str) -> Optional[dict]:
    for opp in store['opportunities']:
        if opp.get('client_id') == client_id and opp.get('stage') not in ARCHIVE_STAGES:
            return opp
    return None

def _pipeline_summary(store: dict) -> list:
    stages = []
    for stage in PIPELINE_STAGES:
        items = [o for o in store['opportunities'] if o.get('stage') == stage and not o.get('archived')]
        total = sum(int(o.get('amount') or 0) for o in items)
        stages.append({'stage': stage, 'count': len(items), 'total': total, 'items': items})
    return stages

def _dashboard(store: dict) -> dict:
    open_tasks = [t for t in store['tasks'] if not t.get('done')]
    hot_opps = sorted(
        [o for o in store['opportunities'] if o.get('stage') not in ARCHIVE_STAGES and not o.get('archived')],
        key=lambda o: o.get('updated_at', ''),
        reverse=True
    )[:5]
    open_pipeline = [o for o in store['opportunities'] if o.get('stage') not in ARCHIVE_STAGES and not o.get('archived')]
    won_pipeline = [o for o in store['opportunities'] if o.get('stage') == '成交']
    lost_pipeline = [o for o in store['opportunities'] if o.get('stage') == '丢单']
    return {
        'metrics': {
            'clients': len(store['clients']),
            'open_opportunities': len(open_pipeline),
            'open_tasks': len(open_tasks),
            'pipeline_amount': sum(int(o.get('amount') or 0) for o in open_pipeline),
            'won_amount': sum(int(o.get('amount') or 0) for o in won_pipeline),
            'lost_amount': sum(int(o.get('amount') or 0) for o in lost_pipeline),
            'lost_opportunities': len(lost_pipeline)
        },
        'tasks': open_tasks[:8],
        'hot_opportunities': hot_opps
    }

def _workspace_payload(store: dict) -> dict:
    return {
        'dashboard': _dashboard(store),
        'pipeline': _pipeline_summary(store),
        'clients': store['clients'],
        'activities': store['activities'][-20:]
    }

def _client_detail(store: dict, client_id: str) -> dict:
    client = next((c for c in store['clients'] if c.get('id') == client_id), None)
    if not client:
        raise HTTPException(404, 'Client not found')
    opportunities = [o for o in store['opportunities'] if o.get('client_id') == client_id]
    activities = sorted(
        [a for a in store['activities'] if a.get('client_id') == client_id],
        key=lambda a: a.get('created_at', ''),
        reverse=True
    )
    tasks = sorted(
        [t for t in store['tasks'] if t.get('client_id') == client_id],
        key=lambda t: (t.get('done', False), t.get('created_at', '')),
        reverse=False
    )
    open_tasks = [t for t in tasks if not t.get('done')]
    risks = [o.get('risk') for o in opportunities if o.get('risk')]
    next_actions = [o.get('next_action') for o in opportunities if o.get('next_action')]
    return {
        'client': client,
        'opportunities': opportunities,
        'activities': activities[:12],
        'tasks': tasks[:12],
        'brief': {
            'open_tasks': len(open_tasks),
            'open_opportunities': len([o for o in opportunities if o.get('stage') not in ARCHIVE_STAGES and not o.get('archived')]),
            'pipeline_amount': sum(int(o.get('amount') or 0) for o in opportunities if o.get('stage') not in ARCHIVE_STAGES and not o.get('archived')),
            'latest_activity': activities[0] if activities else None,
            'next_action': next_actions[0] if next_actions else '',
            'risk': risks[0] if risks else ''
        }
    }

def _find_client_by_id(store: dict, client_id: str) -> Optional[dict]:
    return next((c for c in store['clients'] if c.get('id') == client_id), None)

def _find_opportunity_by_id(store: dict, opp_id: str) -> Optional[dict]:
    return next((o for o in store['opportunities'] if o.get('id') == opp_id), None)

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
def _calendar_result(days: int = 7) -> dict:
    """通过 osascript 获取日历事件，并返回可展示的集成状态。"""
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
        if r.returncode != 0:
            msg = (r.stderr or 'Calendar 暂时不可用').strip()
            return {'status': 'unavailable', 'message': msg, 'events': []}
        if not r.stdout.strip() or r.stdout.strip() == 'EMPTY':
            return {'status': 'ok', 'message': '未来 7 天暂无日程', 'events': []}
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
        events.sort(key=lambda e: (e.get('date', ''), e.get('time', '')))
        return {'status': 'ok', 'message': '', 'events': events}
    except subprocess.TimeoutExpired:
        return {'status': 'unavailable', 'message': 'Calendar 响应超时，请检查系统权限', 'events': []}
    except Exception as exc:
        return {'status': 'unavailable', 'message': str(exc), 'events': []}

def _get_calendar_events(days: int = 7) -> list:
    return _calendar_result(days)['events']

# ─── Reminders helpers ───────────────────────────────────
def _reminders_result() -> dict:
    """获取待办：优先 remindctl，不可用时返回可展示的降级原因。"""
    try:
        r = subprocess.run(['remindctl', 'today', '--json'],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            reminders = [{'id': d.get('id',''), 'title': d.get('title',''),
                          'due': d.get('dueDate',''), 'list': d.get('list',''),
                          'completed': d.get('completed',False)}
                         for d in (data if isinstance(data,list) else [])]
            return {'status': 'ok', 'source': 'remindctl', 'message': '', 'reminders': reminders}
        msg = (r.stderr or 'Reminders 暂无可读取数据').strip()
        status = 'permission_required' if 'denied' in msg.lower() or 'access' in msg.lower() else 'unavailable'
        return {'status': status, 'source': 'remindctl', 'message': msg, 'reminders': []}
    except FileNotFoundError:
        return {'status': 'unavailable', 'source': 'remindctl', 'message': '未安装 remindctl，已仅显示 SalesMate 任务', 'reminders': []}
    except subprocess.TimeoutExpired:
        return {'status': 'permission_required', 'source': 'remindctl', 'message': '提醒事项访问超时，请检查系统授权', 'reminders': []}
    except Exception as exc:
        return {'status': 'unavailable', 'source': 'remindctl', 'message': str(exc), 'reminders': []}

def _get_reminders() -> list:
    return _reminders_result()['reminders']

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

class IngestNoteReq(BaseModel):
    content: str = ''
    extraction: dict = {}

class TaskUpdateReq(BaseModel):
    done: bool = True

class OpportunityUpdateReq(BaseModel):
    stage: str = ''
    amount: Optional[int] = None
    next_action: str = ''
    next_due: str = ''
    risk: str = ''

class ClientUpsertReq(BaseModel):
    name: str
    industry: str = ''
    summary: str = ''

class OpportunityCreateReq(BaseModel):
    client_id: str
    stage: str = '新线索'
    amount: Optional[int] = 0
    next_action: str = ''
    next_due: str = ''
    risk: str = ''

class OpportunityArchiveReq(BaseModel):
    outcome: str
    reason: str = ''

class ActivityCreateReq(BaseModel):
    client_id: str
    opportunity_id: str = ''
    summary: str = ''
    content: str = ''

class TaskCreateReq(BaseModel):
    client_id: str
    opportunity_id: str = ''
    title: str
    priority: str = '中'
    due: str = ''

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
        'workspace_store': str(STORE_PATH)
    }

@app.get('/api/integrations/status')
async def integrations_status():
    return {
        'reminders': _reminders_result(),
        'calendar': _calendar_result(1)
    }

@app.get('/api/workspace')
async def workspace():
    store = _load_store()
    return _workspace_payload(store)

@app.get('/api/pipeline')
async def pipeline():
    store = _load_store()
    return {'pipeline': _pipeline_summary(store)}

@app.get('/api/clients/{client_id}')
async def client_detail(client_id: str):
    store = _load_store()
    return _client_detail(store, client_id)

@app.post('/api/clients')
async def create_client(req: ClientUpsertReq):
    store = _load_store()
    name = req.name.strip()
    if not name:
        raise HTTPException(400, 'Client name is required')
    existing = _find_client(store, name)
    if existing:
        raise HTTPException(409, 'Client already exists')
    ts = _now_iso()
    client = {
        'id': _slug('cli'),
        'name': name,
        'industry': req.industry.strip(),
        'summary': req.summary.strip(),
        'created_at': ts,
        'updated_at': ts
    }
    store['clients'].append(client)
    _save_store(store)
    return {'ok': True, 'client': client, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, client['id'])}

@app.post('/api/clients/{client_id}')
async def update_client(client_id: str, req: ClientUpsertReq):
    store = _load_store()
    client = _find_client_by_id(store, client_id)
    if not client:
        raise HTTPException(404, 'Client not found')
    name = req.name.strip()
    if not name:
        raise HTTPException(400, 'Client name is required')
    duplicate = next((c for c in store['clients'] if c.get('name') == name and c.get('id') != client_id), None)
    if duplicate:
        raise HTTPException(409, 'Client name already exists')
    client['name'] = name
    client['industry'] = req.industry.strip()
    client['summary'] = req.summary.strip()
    client['updated_at'] = _now_iso()
    for opp in store['opportunities']:
        if opp.get('client_id') == client_id:
            opp['client_name'] = name
    for activity in store['activities']:
        if activity.get('client_id') == client_id:
            activity['client_name'] = name
    _save_store(store)
    return {'ok': True, 'client': client, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, client_id)}

@app.post('/api/tasks/{task_id}/complete')
async def complete_task(task_id: str, req: TaskUpdateReq):
    store = _load_store()
    for task in store['tasks']:
        if task.get('id') == task_id:
            task['done'] = req.done
            task['completed_at'] = _now_iso() if req.done else ''
            _save_store(store)
            return {'ok': True, 'task': task}
    raise HTTPException(404, 'Task not found')

@app.post('/api/tasks')
async def create_task(req: TaskCreateReq):
    store = _load_store()
    client = _find_client_by_id(store, req.client_id)
    if not client:
        raise HTTPException(404, 'Client not found')
    opp = _find_opportunity_by_id(store, req.opportunity_id) if req.opportunity_id else _find_open_opportunity(store, req.client_id)
    ts = _now_iso()
    task = {
        'id': _slug('tsk'),
        'title': req.title.strip(),
        'client_id': client['id'],
        'opportunity_id': opp.get('id') if opp else '',
        'priority': req.priority or '中',
        'due': req.due.strip(),
        'done': False,
        'source': 'manual',
        'created_at': ts
    }
    if not task['title']:
        raise HTTPException(400, 'Task title is required')
    store['tasks'].append(task)
    if opp:
        opp['next_action'] = task['title']
        opp['next_due'] = task['due']
        opp['updated_at'] = ts
    _save_store(store)
    return {'ok': True, 'task': task, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, client['id'])}

@app.post('/api/activities')
async def create_activity(req: ActivityCreateReq):
    store = _load_store()
    client = _find_client_by_id(store, req.client_id)
    if not client:
        raise HTTPException(404, 'Client not found')
    opp = _find_opportunity_by_id(store, req.opportunity_id) if req.opportunity_id else _find_open_opportunity(store, req.client_id)
    ts = _now_iso()
    content = req.content.strip()
    summary = req.summary.strip() or content[:60] or '手动跟进记录'
    activity = {
        'id': _slug('act'),
        'client_id': client['id'],
        'opportunity_id': opp.get('id') if opp else '',
        'client_name': client.get('name', ''),
        'summary': summary,
        'content': content,
        'created_at': ts
    }
    if not content:
        raise HTTPException(400, 'Activity content is required')
    store['activities'].append(activity)
    client['updated_at'] = ts
    if opp:
        opp['updated_at'] = ts
    _save_store(store)
    return {'ok': True, 'activity': activity, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, client['id'])}

@app.post('/api/opportunities/{opp_id}')
async def update_opportunity(opp_id: str, req: OpportunityUpdateReq):
    store = _load_store()
    for opp in store['opportunities']:
        if opp.get('id') == opp_id:
            if req.stage:
                if req.stage not in PIPELINE_STAGES:
                    raise HTTPException(400, 'Invalid pipeline stage')
                opp['stage'] = req.stage
            if req.amount is not None:
                opp['amount'] = max(0, int(req.amount))
            if req.next_action != '':
                opp['next_action'] = req.next_action
            if req.next_due != '':
                opp['next_due'] = req.next_due
            if req.risk != '':
                opp['risk'] = req.risk
            opp['updated_at'] = _now_iso()
            _save_store(store)
            return {'ok': True, 'opportunity': opp}
    raise HTTPException(404, 'Opportunity not found')

@app.post('/api/opportunities')
async def create_opportunity(req: OpportunityCreateReq):
    store = _load_store()
    client = _find_client_by_id(store, req.client_id)
    if not client:
        raise HTTPException(404, 'Client not found')
    if req.stage not in PIPELINE_STAGES:
        raise HTTPException(400, 'Invalid pipeline stage')
    ts = _now_iso()
    opp = {
        'id': _slug('opp'),
        'client_id': client['id'],
        'client_name': client['name'],
        'stage': req.stage,
        'amount': max(0, int(req.amount or 0)),
        'next_action': req.next_action.strip(),
        'next_due': req.next_due.strip(),
        'risk': req.risk.strip(),
        'updated_at': ts
    }
    store['opportunities'].append(opp)
    client['updated_at'] = ts
    _save_store(store)
    return {'ok': True, 'opportunity': opp, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, client['id'])}

@app.post('/api/opportunities/{opp_id}/archive')
async def archive_opportunity(opp_id: str, req: OpportunityArchiveReq):
    store = _load_store()
    opp = _find_opportunity_by_id(store, opp_id)
    if not opp:
        raise HTTPException(404, 'Opportunity not found')
    outcome = req.outcome.strip()
    if outcome not in ARCHIVE_STAGES:
        raise HTTPException(400, 'Outcome must be 成交 or 丢单')
    ts = _now_iso()
    opp['stage'] = outcome
    opp['archived'] = outcome == '丢单'
    opp['archive_reason'] = req.reason.strip()
    opp['archived_at'] = ts
    opp['updated_at'] = ts
    client = _find_client_by_id(store, opp.get('client_id', ''))
    if client:
        client['updated_at'] = ts
    if req.reason.strip():
        store['activities'].append({
            'id': _slug('act'),
            'client_id': opp.get('client_id', ''),
            'opportunity_id': opp['id'],
            'client_name': opp.get('client_name', ''),
            'summary': f'{outcome}归档',
            'content': req.reason.strip(),
            'created_at': ts
        })
    _save_store(store)
    return {'ok': True, 'opportunity': opp, 'workspace': _workspace_payload(store), 'client_detail': _client_detail(store, opp.get('client_id', ''))}

@app.post('/api/notes/ingest')
async def ingest_note(req: IngestNoteReq):
    store = _load_store()
    extraction = req.extraction or {}
    clients = extraction.get('clients') or []
    todos = extraction.get('todos') or []
    risks = extraction.get('risks') or []
    summary = extraction.get('summary') or (req.content[:80] if req.content else '销售跟进记录')
    ts = _now_iso()

    touched_clients = []
    touched_opps = []

    if not clients:
        clients = [{'name': '未归档客户', 'key_info': summary, 'company_intro': ''}]

    for item in clients:
        name = (item.get('name') or '').strip() or '未命名客户'
        client = _find_client(store, name)
        if not client:
            client = {
                'id': _slug('cli'),
                'name': name,
                'industry': '',
                'summary': item.get('company_intro') or item.get('key_info') or '',
                'created_at': ts,
                'updated_at': ts
            }
            store['clients'].append(client)
        else:
            client['summary'] = item.get('company_intro') or item.get('key_info') or client.get('summary', '')
            client['updated_at'] = ts
        touched_clients.append(client)

        opp = _find_open_opportunity(store, client['id'])
        if not opp:
            opp = {
                'id': _slug('opp'),
                'client_id': client['id'],
                'client_name': client['name'],
                'stage': '新线索',
                'amount': 0,
                'next_action': '',
                'next_due': '',
                'risk': '',
                'updated_at': ts
            }
            store['opportunities'].append(opp)
        opp['updated_at'] = ts
        if item.get('key_info'):
            opp['next_action'] = opp.get('next_action') or item.get('key_info')
        touched_opps.append(opp)

    primary_client = touched_clients[0]
    primary_opp = touched_opps[0]
    activity = {
        'id': _slug('act'),
        'client_id': primary_client['id'],
        'opportunity_id': primary_opp['id'],
        'client_name': primary_client['name'],
        'summary': summary,
        'content': req.content,
        'created_at': ts
    }
    store['activities'].append(activity)

    for todo in todos:
        task = {
            'id': _slug('tsk'),
            'title': todo.get('task') or '跟进客户',
            'client_id': primary_client['id'],
            'opportunity_id': primary_opp['id'],
            'priority': todo.get('priority') or '中',
            'due': todo.get('due') or '',
            'done': False,
            'source': 'note_extract',
            'created_at': ts
        }
        store['tasks'].append(task)
        if not primary_opp.get('next_action'):
            primary_opp['next_action'] = task['title']
            primary_opp['next_due'] = task['due']

    if risks:
        primary_opp['risk'] = '；'.join([r.get('item', '') for r in risks if r.get('item')])[:160]

    _save_store(store)
    return {
        'ok': True,
        'clients': touched_clients,
        'opportunities': touched_opps,
        'activity': activity,
        'dashboard': _dashboard(store),
        'pipeline': _pipeline_summary(store)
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
    return _calendar_result(7)

# ─── Reminders ───────────────────────────────────────────
@app.get('/api/reminders')
async def get_reminders():
    return _reminders_result()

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
