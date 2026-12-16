"""Bounded JSON/CSV input and explicit per-row results; no learning code."""
import csv
import io
import json
from itertools import islice
from pathlib import Path
from collections import Counter

COLUMNS=['Полное наименование МТР','text','request','name']
ATTRIBUTES=['family','diameter','wall','strength','group','manufacturing','connection','standards','requirements']
FIELDS=['row','sheet','request','status','reason',*ATTRIBUTES,'rank','candidate','source','score','changes']

class MissingColumnError(ValueError):pass

def choose_column(columns,requested=None):
    mapping={}
    for c in columns:mapping.setdefault(str(c).strip().casefold(),[]).append(c)
    for name in ([requested] if requested else COLUMNS):
        if name and name.strip().casefold() in mapping:
            matching=mapping[name.strip().casefold()]
            if len(matching)>1:raise ValueError('Заголовок столбца неоднозначен; переименуйте повторяющиеся столбцы.')
            return matching[0]
    raise MissingColumnError('Не найден столбец наименования; укажите --column.')


def csv_table(path,column=None):
    """Choose a delimiter using the header and complete records, including decimal commas."""
    raw=Path(path).read_bytes()
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:text=raw.decode('cp1251')
    options=[];errors=[]
    for priority,delimiter in enumerate([';',',','\t']):
        reader=csv.reader(io.StringIO(text,newline=''),delimiter=delimiter,strict=True)
        try:
            header=next(reader,[])
            if not header:continue
            try:choose_column(header,column);recognized=True
            except MissingColumnError:recognized=False
            except ValueError:recognized=True  # Preserve ambiguity for the caller to report.
            rows=[row for row in islice(reader,50) if row]
        except csv.Error as exc:errors.append(exc);continue
        consistency=sum(len(row)==len(header) for row in rows)/len(rows) if rows else 1
        options.append(((recognized,consistency,len(header),-priority),delimiter))
    if not options:
        if errors:raise errors[0]
        raise ValueError('CSV пуст или не содержит заголовок.')
    delimiter=max(options)[1]
    return csv.DictReader(io.StringIO(text,newline=''),delimiter=delimiter,strict=True)

def read_requests(path,column=None,limit=1000,sheet=None,header_row=None):
    path=Path(path)
    if path.stat().st_size>20*1024*1024:raise ValueError('Максимальный размер входного файла — 20 МБ.')
    if path.suffix.lower()!='.xlsx' and (sheet is not None or header_row is not None):raise ValueError('--sheet и --header-row применимы только к XLSX.')
    if path.suffix.lower()=='.json':
        data=json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data,list):raise ValueError('JSON должен содержать список строк или объектов.')
        result=[];found_column=False
        for n,row in enumerate(data,1):
            if isinstance(row,dict):
                try:key=choose_column(row,column)
                except MissingColumnError:value=None
                else:value=row[key];found_column=True
            else:value=row;found_column=True
            result.append({'row':n,'text':value})
        if data and not found_column:raise ValueError('В JSON не найден столбец наименования; укажите --column.')
    elif path.suffix.lower()=='.csv':
        reader=csv_table(path,column)
        if not reader.fieldnames:raise ValueError('CSV пуст или не содержит заголовок.')
        key=choose_column(reader.fieldnames,column)
        result=[{'row':n,'text':row.get(key)} for n,row in enumerate(reader,2)]
    elif path.suffix.lower()=='.xlsx':
        from .excel import read_xlsx
        result=read_xlsx(path,column,sheet,header_row,limit)
    else:raise ValueError('Поддерживаются JSON, CSV и XLSX.')
    if len(result)>limit:raise ValueError(f'В файле больше {limit} позиций; разбейте его на пакеты.')
    if not result:raise ValueError('Нет позиций для обработки.')
    return result

def process_requests(matcher,requests,top_k=5):
    results=[]
    for row in requests:
        text=row['text']
        if row.get('input_error'):
            result={'request':text,'status':'not_found','reason':row['input_error'],'attributes':{},'candidates':[]}
        elif not isinstance(text,str) or not text.strip():
            result={'request':text,'status':'not_found','reason':'empty_or_nontext_input','attributes':{},'candidates':[]}
        else:
            try:result=matcher.match(text,top_k)
            except (ValueError,TypeError,ArithmeticError) as exc:
                result={'request':text,'status':'not_found','reason':'row_processing_error','error_type':type(exc).__name__,'attributes':{},'candidates':[]}
        results.append({'row':row['row'],'sheet':row.get('sheet',''),**result})
    return results,{'positions':len(results),'statuses':dict(Counter(r['status'] for r in results)),
                   'invalid_rows':sum(r['reason'] in {'empty_or_nontext_input','formula_input','excel_cell_error','nontext_input'} for r in results),
                   'row_errors':sum(r['reason']=='row_processing_error' for r in results)}

def excel_text(value):
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):return "'"+value
    return value

def write_csv(path,results):
    from .user_labels import LABELS,readable
    with Path(path).open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=[LABELS[k] for k in FIELDS],delimiter=';')
        writer.writeheader()
        for r in results:
            base={k:r.get(k,'') for k in ['row','sheet','request','status','reason']}
            base.update({k:r.get('attributes',{}).get(k,'') for k in ATTRIBUTES})
            for rank,c in enumerate(r['candidates'] or [None],1):
                item=dict(base)
                if c:item.update({'rank':rank,'candidate':c['text'],'source':c['source'],'score':c['score'],'changes':c.get('changes',{})})
                writer.writerow({LABELS[k]:excel_text(readable(item.get(k,''),k)) for k in FIELDS})
