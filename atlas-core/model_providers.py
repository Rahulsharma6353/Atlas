"""Explicit provider selection. Adapters supply text; Atlas owns all context/actions."""
from dataclasses import asdict
import base64
import json
from pathlib import Path
import re
import threading
from urllib.parse import quote, urlsplit

from model_config import _validate
from model_contract import InferenceError, InferenceUnavailable
from model_codex import CodexRuntime
from model_http import HttpTransport, MAX_BYTES, ProviderFailure, check_request
from secret_store import load

_THINK_RE = re.compile(r'<think>.*?</think>\s*', re.S | re.I)


def _is_loopback(endpoint):
    if not isinstance(endpoint, str) or not endpoint:
        return False
    parsed = urlsplit(endpoint)
    return parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', 'localhost', '::1'}


_LOCAL_VISION_PREFIXES = (
    'gemma4', 'gemma3', 'qwen3.6', 'qwen3.5', 'qwen2.5vl', 'qwen2-vl',
    'llava', 'minicpm-v', 'llama3.2-vision', 'pixtral', 'atlas-frontier',
)


def _is_local_vision_model(model_id):
    low = str(model_id or '').strip().lower()
    return any(low == p or low.startswith(p + ':') or low.startswith(p + '-') for p in _LOCAL_VISION_PREFIXES)


class ModelSecrets:
    def __init__(self, data_dir=None, *, loader=None):
        self.data_dir=Path(data_dir or Path(__file__).parent/'data')
        self.loader=loader or load

    def key(self, provider_id):
        if provider_id == 'grok':
            try:
                from grok_auth import access_token
                token = access_token(self.data_dir)
            except Exception:
                token = ''
            if isinstance(token, str) and token and not any(ord(c) < 32 or ord(c) == 127 for c in token):
                return token
        store={'openai':'openai','anthropic':'claude','gemini':'google','deepseek':'deepseek','compatible':'compatible','grok':'grok'}.get(provider_id)
        if store is None:
            return ''
        try:
            key=self.loader(self.data_dir/(store+'-key.dpapi'))
            return key if isinstance(key,str) and key and not any(ord(c)<32 or ord(c)==127 for c in key) else ''
        except Exception:
            raise InferenceUnavailable() from None


def _images(paths):
    images=[]; total=0
    for path in paths:
        with Path(path).open('rb') as handle:
            data=handle.read(MAX_BYTES+1)
        total+=len(data)
        if total>MAX_BYTES:
            raise ProviderFailure('size')
        if data.startswith(b'\x89PNG\r\n\x1a\n'): mime='image/png'
        elif data.startswith(b'\xff\xd8\xff'): mime='image/jpeg'
        elif data.startswith((b'GIF87a',b'GIF89a')): mime='image/gif'
        elif data.startswith(b'RIFF') and data[8:12]==b'WEBP': mime='image/webp'
        else: raise InferenceUnavailable()
        images.append((mime,base64.b64encode(data).decode('ascii')))
    return images


def _text(parts):
    if not parts or any(not isinstance(p,str) for p in parts):
        raise ProviderFailure('output')
    result='\n'.join(parts).strip()
    if not result or len(result.encode('utf-8'))>MAX_BYTES:
        raise ProviderFailure('output')
    return result


class ProviderRegistry:
    def __init__(self, data_dir=None, *, secrets=None, http=None, codex=None):
        self.secrets=secrets or ModelSecrets(data_dir)
        self.http=http or HttpTransport()
        self.codex=codex or CodexRuntime(data_dir)
        self._health={}
        self._epochs={}
        self._lock=threading.Lock()

    def invalidate(self,provider_id):
        """Key/sign-in writes must clear old connection evidence, including in-flight calls."""
        with self._lock:
            self._epochs[provider_id]=self._epochs.get(provider_id,0)+1
            self._health={snapshot:health for snapshot,health in self._health.items()
                          if snapshot.provider!=provider_id}

    def _validated(self,snapshot):
        try: return _validate(asdict(snapshot))
        except Exception: raise InferenceUnavailable() from None

    def status(self,snapshot):
        snapshot=self._validated(snapshot)
        has_vision = (
            _is_loopback(snapshot.endpoint) and _is_local_vision_model(snapshot.model)
            if snapshot.provider == 'compatible'
            else snapshot.provider not in ('compatible', 'grok', 'deepseek')
        )
        result={'name':snapshot.provider,'model':snapshot.model,'text':True,
                'vision':has_vision,'configured':False,'available':False,
                'state':'disabled','message':'Reasoning is disabled in Local only mode.'}
        if snapshot.mode=='local_only':
            return result
        try:
            if snapshot.provider=='codex':
                configured=self.codex.configured()
            elif snapshot.provider=='compatible' and _is_loopback(snapshot.endpoint):
                configured=True
            else:
                configured=bool(self.secrets.key(snapshot.provider))
        except Exception:
            configured=False
        result['configured']=configured
        result.update(state='unverified' if configured else 'unavailable',
                      message='Model connection has not been verified.' if configured else 'Model credentials or runtime are unavailable.')
        with self._lock:
            health=self._health.get(snapshot)
        if configured and health:
            result.update(health)
        return result

    def complete(self,request,snapshot):
        snapshot=self._validated(snapshot)
        if snapshot.mode=='local_only':
            raise InferenceUnavailable()
        check_request(request)
        with self._lock:
            epoch=self._epochs.get(snapshot.provider,0)
        try:
            local_vision_ok = snapshot.provider == 'compatible' and _is_loopback(snapshot.endpoint) and _is_local_vision_model(snapshot.model)
            if request.images and snapshot.provider in ('compatible', 'grok', 'deepseek') and not local_vision_ok:
                raise InferenceUnavailable()
            if snapshot.provider=='codex':
                if not self.codex.configured():
                    raise InferenceUnavailable()
                _images(request.images)
                answer=_text([self.codex.complete(request,snapshot)])
            else:
                key=self.secrets.key(snapshot.provider)
                if not key and not (snapshot.provider=='compatible' and _is_loopback(snapshot.endpoint)):
                    raise InferenceUnavailable()
                url,headers,payload=self._wire(request,snapshot,key)
                check_request(request)
                response=self.http.post(request,url,headers,payload)
                check_request(request)
                if response.status in (401,403): raise ProviderFailure('authentication')
                if response.status in (402,429): raise ProviderFailure('rate_limit')
                if 300<=response.status<400: raise ProviderFailure('redirect')
                if not 200<=response.status<300: raise ProviderFailure('transport')
                if len(response.body)>MAX_BYTES: raise ProviderFailure('size')
                answer=self._parse(snapshot.provider,json.loads(response.body))
            check_request(request)
        except Exception as error:
            safe=error if isinstance(error,InferenceError) else ProviderFailure('output')
            with self._lock:
                if self._epochs.get(snapshot.provider,0)==epoch:
                    if len(self._health)>=64 and snapshot not in self._health:
                        self._health.pop(next(iter(self._health)))
                    self._health[snapshot]={'available':False,'state':'unavailable','message':str(safe)}
            raise safe from None
        with self._lock:
            # Bound historical snapshots, never retain credentials or private state.
            if self._epochs.get(snapshot.provider,0)==epoch:
                if len(self._health)>=64 and snapshot not in self._health:
                    self._health.pop(next(iter(self._health)))
                self._health[snapshot]={'available':True,'state':'connected','message':'Model connection verified by a successful response.'}
        return answer

    def _wire(self,request,snapshot,key):
        state=json.dumps(dict(request.state),ensure_ascii=False,allow_nan=False)
        images=_images(request.images)
        headers={'Content-Type':'application/json'}
        model=snapshot.model
        if snapshot.provider=='openai':
            headers['Authorization']='Bearer '+key
            content=[{'type':'input_text','text':state}]+[{'type':'input_image','image_url':f'data:{mime};base64,{data}'} for mime,data in images]
            return 'https://api.openai.com/v1/responses',headers,{'model':model,'instructions':request.system,'input':[{'role':'user','content':content}],'store':False,'max_output_tokens':4096}
        if snapshot.provider=='anthropic':
            headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
            content=[{'type':'text','text':state}]+[{'type':'image','source':{'type':'base64','media_type':mime,'data':data}} for mime,data in images]
            return 'https://api.anthropic.com/v1/messages',headers,{'model':model,'system':request.system,'messages':[{'role':'user','content':content}],'max_tokens':4096}
        if snapshot.provider=='gemini':
            headers['x-goog-api-key']=key
            parts=[{'text':state}]+[{'inlineData':{'mimeType':mime,'data':data}} for mime,data in images]
            return 'https://generativelanguage.googleapis.com/v1beta/models/'+quote(model,safe='')+':generateContent',headers,{'systemInstruction':{'parts':[{'text':request.system}]},'contents':[{'role':'user','parts':parts}],'generationConfig':{'maxOutputTokens':4096}}
        if key:
            headers['Authorization']='Bearer '+key
        user_content = (
            [{'type':'text','text':state}] + [{'type':'image_url','image_url':{'url':f'data:{mime};base64,{data}'}} for mime,data in images]
            if images and snapshot.provider == 'compatible'
            else state
        )
        chat={'model':model,'messages':[{'role':'system','content':request.system},{'role':'user','content':user_content}],'stream':False}
        if snapshot.provider=='grok':
            return 'https://api.x.ai/v1/chat/completions',headers,chat
        if snapshot.provider=='deepseek':
            return 'https://api.deepseek.com/v1/chat/completions',headers,chat
        if snapshot.provider=='compatible' and _is_loopback(snapshot.endpoint):
            req_lane = request.state.get('route_lane') if isinstance(request.state, dict) else None
            if req_lane == 'complex' and request.purpose == 'reply':
                chat['reasoning_effort'] = 'medium'
            else:
                chat['reasoning_effort'] = 'none'
            chat['temperature']=0.15
            if request.purpose in ('plan','teaching'):
                chat['response_format']={'type':'json_object'}
        return snapshot.endpoint.rstrip('/')+'/chat/completions',headers,chat

    def _parse(self,provider,body):
        try:
            if provider=='openai':
                if body['status']!='completed': raise ValueError()
                parts=[]
                for item in body['output']:
                    if item['type']=='reasoning': continue
                    if item['type']!='message': raise ValueError()
                    for part in item['content']:
                        if part['type']!='output_text': raise ValueError()
                        parts.append(part['text'])
                return _text(parts)
            if provider=='anthropic':
                if body['stop_reason'] not in ('end_turn','stop_sequence'): raise ValueError()
                if any(p['type']!='text' for p in body['content']): raise ValueError()
                return _text([p['text'] for p in body['content']])
            if provider=='gemini':
                candidate=body['candidates'][0]
                if candidate['finishReason']!='STOP': raise ValueError()
                parts=candidate['content']['parts']
                if any('text' not in p for p in parts): raise ValueError()
                return _text([p['text'] for p in parts if not p.get('thought',False)])
            choice=body['choices'][0]
            if choice['finish_reason']!='stop' or choice['message'].get('tool_calls'): raise ValueError()
            content=choice['message']['content']
            if provider in ('compatible','deepseek') and isinstance(content,str):
                content=_THINK_RE.sub('',content).strip()
            return _text([content])
        except (ValueError,KeyError,TypeError,IndexError):
            raise ProviderFailure('output') from None
