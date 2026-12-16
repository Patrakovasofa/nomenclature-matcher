"""Local XLSX import/export for the application; formulas are never evaluated."""
import json
import math
from pathlib import Path
import re
from zipfile import ZipFile,BadZipFile
from xml.etree.ElementTree import ParseError
from contextlib import contextmanager

from .batch import choose_column,MissingColumnError,ATTRIBUTES

MAX_SCAN_ROWS=10000
MAX_COLUMNS=256
MAX_UNCOMPRESSED=100*1024*1024

def find_header(ws,column=None,header_row=None):
    start,end=(header_row,header_row) if header_row else (1,min(20,ws.max_row or 20))
    for row_number,cells in enumerate(ws.iter_rows(min_row=start,max_row=end,max_col=min(ws.max_column or MAX_COLUMNS,MAX_COLUMNS)),start):
        values=[c.value for c in cells]
        try:key=choose_column(values,column)
        except MissingColumnError:continue
        return row_number,values.index(key)
    return None

@contextmanager
def open_xlsx(path):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    try:
        with ZipFile(path) as z:
            if not {'[Content_Types].xml','xl/workbook.xml'}<=set(z.namelist()):raise ValueError('Файл не является книгой XLSX.')
            if sum(i.file_size for i in z.infolist())>MAX_UNCOMPRESSED:raise ValueError('Распакованный XLSX превышает допустимый объём.')
        wb=load_workbook(path,read_only=True,data_only=False,keep_links=False)
        try:yield wb
        finally:wb.close()
    except (BadZipFile,InvalidFileException,ParseError,EOFError,KeyError,TypeError) as exc:
        raise ValueError('Повреждённый или неподдерживаемый XLSX-файл.') from exc


def read_xlsx(path,column=None,sheet=None,header_row=None,limit=1000):
    if header_row is not None and not 1<=header_row<=MAX_SCAN_ROWS:raise ValueError('Некорректный номер строки заголовка.')
    with open_xlsx(path) as wb:
        if sheet is not None and sheet not in wb.sheetnames:raise ValueError('Указанный лист отсутствует в XLSX.')
        sheets=[wb[sheet]] if sheet else wb.worksheets
        matches=[]
        for ws in sheets:
            header=find_header(ws,column,header_row)
            if header:matches.append((ws,header))
        if not matches:raise ValueError('Не найден заголовок наименования в XLSX; укажите --column и при необходимости --header-row.')
        if len(matches)>1:raise ValueError('Подходящих листов несколько; укажите --sheet: '+', '.join(ws.title for ws,_ in matches))
        ws,(header,index)=matches[0]
        if (ws.max_row or 0)>MAX_SCAN_ROWS or (ws.max_column or 0)>MAX_COLUMNS:raise ValueError('Лист превышает ограничение сканирования 10000 строк / 256 столбцов.')
        results=[];blanks=[]
        for row_number,cells in enumerate(ws.iter_rows(min_row=header+1,max_col=ws.max_column),header+1):
            if all(c.value is None for c in cells):
                blanks.append({'row':row_number,'sheet':ws.title,'text':None});continue
            results.extend(blanks);blanks=[]
            cell=cells[index];value=cell.value
            row={'row':row_number,'sheet':ws.title,'text':value}
            if cell.data_type=='f':row['input_error']='formula_input'
            elif cell.data_type=='e':row['input_error']='excel_cell_error'
            elif value is not None and not isinstance(value,str):
                row['text']=str(value);row['input_error']='nontext_input'
            results.append(row)
            if len(results)>limit:raise ValueError(f'В файле больше {limit} позиций; разбейте его на пакеты.')
        return results

RESULT_COLUMNS=[('row','Строка'),('sheet','Исходный лист'),('request','Исходная позиция'),('status','Статус'),('reason','Причина'),
 ('family','Вид трубы'),('diameter','Диаметр, мм'),('wall','Стенка, мм'),('strength','Класс / группа прочности'),('group','Номер группы'),
 ('manufacturing','Способ изготовления'),('connection','Соединение'),('standards','Стандарты'),('requirements','Требования')]
CANDIDATE_COLUMNS=[('row','Строка'),('sheet','Исходный лист'),('request','Исходная позиция'),('rank','Ранг'),('candidate','Кандидат'),('source','Источник'),('score','Оценка'),('changes','Изменения атрибутов')]
ERROR_COLUMNS=[('row','Строка'),('sheet','Исходный лист'),('request','Исходная позиция'),('reason','Причина'),('error_type','Тип ошибки')]
NUMERIC={'row','rank','diameter','wall','score'}

def cell_value(value,key):
    from .user_labels import readable
    if key not in NUMERIC:value=readable(value,key)
    if value is None or value=='':return None
    if isinstance(value,(dict,list,tuple)):value=json.dumps(value,ensure_ascii=False)
    if key in NUMERIC:
        number=float(value)
        if not math.isfinite(number):raise ValueError('В XLSX нельзя сохранить бесконечное числовое значение.')
        return number
    value=str(value)
    value=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',lambda m:f'\\u{ord(m[0]):04x}',value)
    if len(value)>32767:raise ValueError('Текст превышает ограничение ячейки XLSX в 32767 символов.')
    return value

def write_xlsx(path,results):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.worksheet.table import Table,TableStyleInfo
    path=Path(path)
    if path.exists():raise ValueError('XLSX уже существует; перезапись запрещена.')
    result_rows=[];candidate_rows=[];error_rows=[]
    for r in results:
        base={k:r.get(k,'') for k in ['row','sheet','request','status','reason']}
        result_rows.append({**base,**{k:r.get('attributes',{}).get(k,'') for k in ATTRIBUTES}})
        for rank,c in enumerate(r['candidates'],1):
            candidate_rows.append({**base,'rank':rank,'candidate':c['text'],'source':{'history':'из истории','generated':'собран по шаблону'}.get(c['source'],c['source']),'score':c['score'],'changes':c.get('changes',{})})
        if r['status']=='not_found' or r.get('error_type'):error_rows.append({**base,'error_type':r.get('error_type','')})
    tables=[('Результаты',RESULT_COLUMNS,result_rows,'ResultsTable'),('Кандидаты',CANDIDATE_COLUMNS,candidate_rows,'CandidatesTable'),('Ошибки',ERROR_COLUMNS,error_rows,'ErrorsTable')]
    # Validate before creating a workbook: no silent text truncation.
    prepared=[(name,columns,[[cell_value(row.get(k),k) for k,_ in columns] for row in rows],table_name) for name,columns,rows,table_name in tables]
    wb=Workbook();wb.remove(wb.active)
    for name,columns,rows,table_name in prepared:
        ws=wb.create_sheet(name);ws.sheet_view.showGridLines=False;ws.freeze_panes='A2'
        ws.append([label for _,label in columns])
        for row_number,row in enumerate(rows,2):
            ws.append(row)
            for column_number in range(1,len(columns)+1):
                cell=ws.cell(row_number,column_number)
                if isinstance(cell.value,str):cell.data_type='s'
                cell.alignment=Alignment(vertical='center',wrap_text=True)
                cell.font=Font(name='Calibri',size=11)
            longest=max((len(str(v)) for v in row if v is not None),default=0)
            ws.row_dimensions[row_number].height=min(409,max(30,15*(longest//85+1)))
        for cell in ws[1]:
            cell.font=Font(name='Calibri',bold=True,color='FFFFFF',size=11)
            cell.fill=PatternFill('solid',fgColor='203864');cell.alignment=Alignment(wrap_text=True,vertical='center')
        ws.row_dimensions[1].height=32
        for i,(key,_) in enumerate(columns,1):
            from openpyxl.utils import get_column_letter
            ws.column_dimensions[get_column_letter(i)].width=75 if key in {'request','candidate','changes'} else 45 if key in {'standards','requirements','reason'} else 23 if key in {'source','manufacturing','status'} else 18
            if key in NUMERIC:
                for (cell,) in ws.iter_rows(min_row=2,min_col=i,max_col=i):
                    cell.number_format='0.0000' if key=='score' else '0.########' if key in {'diameter','wall'} else '0'
        if rows:
            table=Table(displayName=table_name,ref=ws.dimensions)
            table.tableStyleInfo=TableStyleInfo(name='TableStyleMedium2',showRowStripes=True)
            ws.add_table(table)
    path.parent.mkdir(parents=True,exist_ok=True)
    wb.save(path);wb.close()
