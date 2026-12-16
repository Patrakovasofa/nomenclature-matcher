"""A loopback-only UI using the saved matcher and shared batch/export functions."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import logging
from pathlib import Path
import secrets
import shutil
from threading import Lock
import time
from urllib.parse import urlsplit,parse_qs
from uuid import uuid4

from .batch import read_requests,process_requests
from .export import export_results,FILENAMES
from .preview import inspect_file

LOG=logging.getLogger(__name__)
MAX_UPLOAD=20*1024*1024
MIME={'results.json':'application/json; charset=utf-8','summary.json':'application/json; charset=utf-8',
      'results.csv':'text/csv; charset=utf-8','results.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}


class BusyError(ValueError):pass


def optional_row(value):
    if value is None or value=='':return None
    if isinstance(value,bool) or not str(value).isdigit():raise ValueError('Номер строки заголовка должен быть целым числом.')
    return int(value)


class Application:
    def __init__(self,matcher,root,model_sha256,candidate_version=3,top_k=5,model_load_seconds=0):
        self.matcher=matcher;self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.model_sha256=model_sha256;self.candidate_version=candidate_version;self.top_k=top_k
        self.model_load_seconds=model_load_seconds
        self.token=secrets.token_urlsafe(32);self.lock=Lock()
        self.uploads=OrderedDict();self.jobs=OrderedDict()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='pipe-inference')

    def upload(self,name,content):
        suffix=Path(name).suffix.lower()
        if suffix not in {'.csv','.xlsx'}:raise ValueError('Поддерживаются CSV и XLSX.')
        if not content or len(content)>MAX_UPLOAD:raise ValueError('Файл пуст или превышает 20 МБ.')
        with self.lock:
            key=uuid4().hex;path=self.root/(key+suffix);path.write_bytes(content)
            self.uploads[key]={'path':path,'sha256':hashlib.sha256(content).hexdigest()}
            while len(self.uploads)>3:
                _,old=self.uploads.popitem(last=False);old['path'].unlink(missing_ok=True)
        return {'upload':key}

    def _file(self,key):
        if not isinstance(key,str) or key not in self.uploads:raise ValueError('Файл больше не доступен; загрузите его повторно.')
        return self.uploads[key]

    def _selection(self,data):
        sheet=data.get('sheet');column=data.get('column')
        if any(v is not None and not isinstance(v,str) for v in [sheet,column]):
            raise ValueError('Названия листа и столбца должны быть текстом.')
        return sheet or None,column or None,optional_row(data.get('header_row'))

    def inspect(self,data):
        sheet,_,row=self._selection(data)
        with self.lock:
            return inspect_file(self._file(data.get('upload'))['path'],sheet,row)

    def _requests(self,data):
        sheet,column,row=self._selection(data)
        item=self._file(data.get('upload'))
        return read_requests(item['path'],column=column,sheet=sheet,header_row=row)

    def preview(self,data):
        with self.lock:rows=self._requests(data)
        return {'positions':len(rows),'rows':[{'row':r['row'],'text':str(r['text'])[:500] if r['text'] is not None else '',
                                              'input_error':r.get('input_error','')} for r in rows[:8]]}

    def start(self,data):
        with self.lock:
            if any(j['state']=='running' for j in self.jobs.values()):raise BusyError('Уже обрабатывается заявка. Дождитесь результата.')
            size_policy=data.get('size_policy')
            if size_policy is not None:
                if not hasattr(self.matcher,'for_policy'):raise ValueError('Размерный переключатель доступен в экспериментальном режиме.')
                self.matcher.for_policy(size_policy)
            if data.get('mode')=='text':
                text=data.get('text')
                if not isinstance(text,str):raise ValueError('Введите текст позиции.')
                if len(text)>32767:raise ValueError('Наименование длиннее 32767 символов.')
                rows=[{'row':1,'text':text}];input_hash=hashlib.sha256(text.encode()).hexdigest()
            elif data.get('mode')=='file':
                rows=self._requests(data);input_hash=self._file(data.get('upload'))['sha256']
            else:raise ValueError('Выберите ввод текста или файла.')
            while len(self.jobs)>=3:
                old_id,old=self.jobs.popitem(last=False)
                folder=self.root/old_id
                if folder.exists():
                    if folder.resolve().parent!=self.root:raise ValueError('Неверная папка временных результатов.')
                    shutil.rmtree(folder)
            key=uuid4().hex;self.jobs[key]={'state':'running'}
            self.executor.submit(self._run,key,rows,input_hash,size_policy)
            return {'job':key}

    def _run(self,key,rows,input_hash,size_policy=None):
        start=time.perf_counter()
        try:
            matcher=self.matcher.for_policy(size_policy) if size_policy is not None else self.matcher
            results,summary=process_requests(matcher,rows,self.top_k)
            summary.update({'inference_seconds':time.perf_counter()-start,'model_load_seconds':self.model_load_seconds,
                            'model_sha256':self.model_sha256,'input_sha256':input_hash,
                            'candidate_version':self.candidate_version,'training':False})
            summary['backend']=getattr(matcher,'backend','catboost')
            if summary['backend'] in ['rules','recommendations','learned_recommendations','experimental_sizes']:
                summary['rules_fingerprint']=matcher.fingerprint
                summary['score_kind']='rule_points'
                summary['candidate_policy']=getattr(matcher,'candidate_policy','all_observed')
                if summary['backend'] in ['recommendations','learned_recommendations','experimental_sizes']:
                    summary['score_kind']='recommendation_points' if summary['backend']=='recommendations' else 'history_model_score'
                    summary['history_scope']=matcher.scope
                if summary['backend']=='experimental_sizes':summary['size_policy']=matcher.size_policy
            # UI comparison uses the same parser; matching and ranking remain unchanged.
            for result in results:
                for candidate in result['candidates']:
                    candidate['attributes']=matcher.parse_fn(candidate['text']).to_dict()
            export_results(self.root/key,results,summary,start)
            with self.lock:self.jobs[key]={'state':'done','results':results,'summary':summary}
            LOG.info('Processed %s positions, statuses=%s, row_errors=%s, total=%.3fs',
                     summary['positions'],summary['statuses'],summary['row_errors'],summary['total_seconds'])
        except Exception as exc:
            LOG.exception('Request processing failed')
            message=str(exc) if isinstance(exc,(ValueError,OSError,csv.Error)) else 'Не удалось обработать заявку. Подробности в журнале запуска.'
            with self.lock:self.jobs[key]={'state':'failed','error':message}

    def job(self,key):
        with self.lock:
            if key not in self.jobs:raise ValueError('Результат больше не доступен; выполните поиск повторно.')
            return self.jobs[key]

    def download(self,key,name):
        if name not in FILENAMES:raise ValueError('Неизвестный формат выгрузки.')
        with self.lock:
            if key not in self.jobs or self.jobs[key]['state']!='done':raise ValueError('Результат ещё не готов или уже недоступен.')
            return (self.root/key/name).read_bytes(),MIME[name]

    def close(self):self.executor.shutdown(wait=True)

    def patterns(self,query):
        book=getattr(self.matcher,'book',None)
        if book is None:raise ValueError('Закономерности доступны в режиме рекомендаций.')
        def value(key,default=''):return query.get(key,[default])[0]
        family=value('family');field=value('field');scope=value('scope')
        if family not in ['','НГП','ОБС','НКТ']:raise ValueError('Неизвестный вид трубы.')
        from .history_patterns import RULE_FIELDS
        if field and field not in RULE_FIELDS:raise ValueError('Неизвестный атрибут.')
        if scope not in ['','same_size','size_change']:raise ValueError('Неизвестная группа размеров.')
        minimum=int(value('minimum','3'));offset=int(value('offset','0'))
        if not 1<=minimum<=100000 or not 0<=offset<=100000:raise ValueError('Некорректные параметры страницы.')
        return book.search(family=family,field=field,minimum=minimum,offset=offset,
                           changed_only=value('changed','1')!='0',size_scope=scope)


class LocalServer(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self,address,app,static):
        self.app=app;self.static=Path(static)
        super().__init__(address,Handler)


class Handler(BaseHTTPRequestHandler):
    server_version='PipeLocal'

    def setup(self):
        super().setup();self.connection.settimeout(30)

    def log_message(self,format,*args):
        LOG.info('%s %s',self.command,urlsplit(self.path).path)

    def _send(self,status,body,mime='application/json; charset=utf-8',download=None):
        if not isinstance(body,bytes):body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        if download:self.send_header('Content-Disposition',f'attachment; filename="{download}"')
        self.end_headers();self.wfile.write(body)

    def _allowed(self,path):
        hosts={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        if self.headers.get('Host') not in hosts:
            self._send(403,{'error':'Недопустимый адрес сервера.'});return False
        origin=self.headers.get('Origin')
        if origin and origin not in {'http://'+h for h in hosts}:
            self._send(403,{'error':'Запрос должен исходить с локальной страницы.'});return False
        if path.startswith('/api/') and path!='/api/session' and not secrets.compare_digest(self.headers.get('X-Pipe-Token','').encode(),self.server.app.token.encode()):
            self._send(403,{'error':'Обновите страницу и повторите запрос.'});return False
        return True

    def do_GET(self):self._dispatch(False)
    def do_POST(self):self._dispatch(True)

    def _dispatch(self,post):
        parsed=urlsplit(self.path);path=parsed.path
        try:
            if not self._allowed(path):return
            if post:
                length=self.headers.get('Content-Length','')
                maximum=MAX_UPLOAD if path=='/api/upload' else 1024*1024
                if not length.isdigit() or not 0<int(length)<=maximum:
                    self.close_connection=True;self._send(413,{'error':'Пустой запрос или превышен допустимый размер.'});return
                raw=self.rfile.read(int(length))
                if len(raw)!=int(length):raise ValueError('Файл передан не полностью; повторите загрузку.')
                if path=='/api/upload':
                    name=parse_qs(parsed.query).get('name',[''])[0]
                    self._send(200,self.server.app.upload(name,raw));return
                data=json.loads(raw)
                if not isinstance(data,dict):raise ValueError('Некорректный формат запроса.')
                if path=='/api/inspect':self._send(200,self.server.app.inspect(data));return
                if path=='/api/preview':self._send(200,self.server.app.preview(data));return
                if path=='/api/run':self._send(202,self.server.app.start(data));return
            else:
                if path=='/api/session':
                    matcher=self.server.app.matcher
                    self._send(200,{'token':self.server.app.token,'top_k':self.server.app.top_k,
                        'backend':getattr(matcher,'backend','catboost'),
                        'history_scope':getattr(matcher,'scope',None),
                        'history_request_groups':len(getattr(matcher,'train',[])),
                        'size_policy':getattr(matcher,'size_policy',None),
                        'size_policies':getattr(matcher,'size_policies',[])});return
                if path=='/api/patterns':
                    self._send(200,self.server.app.patterns(parse_qs(parsed.query)));return
                if path.startswith('/api/jobs/'):
                    parts=path.split('/')
                    if len(parts)==4:self._send(200,self.server.app.job(parts[3]));return
                    if len(parts)==5:
                        body,mime=self.server.app.download(parts[3],parts[4]);self._send(200,body,mime,parts[4]);return
                files={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/app.css':('app.css','text/css; charset=utf-8')}
                if path in files:
                    name,mime=files[path];self._send(200,(self.server.static/name).read_bytes(),mime);return
            self._send(404,{'error':'Страница не найдена.'})
        except (BrokenPipeError,ConnectionResetError):pass
        except BusyError as exc:self._send(409,{'error':str(exc)})
        except (ValueError,OSError,csv.Error) as exc:self._send(400,{'error':str(exc)})
        except Exception:
            LOG.exception('Local API failed');self._send(500,{'error':'Внутренняя ошибка. Подробности в журнале запуска.'})
