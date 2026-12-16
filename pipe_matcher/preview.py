"""Small file previews without consulting labels or running the model."""
from .batch import choose_column,csv_table
from .excel import open_xlsx,find_header,MAX_COLUMNS,MAX_SCAN_ROWS


def header_info(values):
    names=[str(v) if v is not None else '' for v in values]
    if len(names)>MAX_COLUMNS:raise ValueError('Допускается не более 256 столбцов.')
    if any(len(v)>500 for v in names):raise ValueError('Заголовок столбца длиннее 500 символов; сократите его.')
    counts={name.strip().casefold():sum(other.strip().casefold()==name.strip().casefold() for other in names) for name in names if name.strip()}
    columns=[{'name':name,'duplicate':counts[name.strip().casefold()]>1} for name in names if name.strip()]
    try:suggested=str(choose_column(values))
    except ValueError:suggested=''
    return columns,suggested


def inspect_file(path,sheet=None,header_row=None):
    if path.stat().st_size>20*1024*1024:raise ValueError('Максимальный размер файла — 20 МБ.')
    if path.suffix=='.csv':
        reader=csv_table(path)
        values=reader.fieldnames
        if not values:raise ValueError('CSV пуст или не содержит заголовок.')
        columns,suggested=header_info(values)
        return {'sheets':[],'sheet':None,'header_row':1,'columns':columns,'column':suggested}
    if path.suffix!='.xlsx':raise ValueError('Загрузите CSV или XLSX.')
    if header_row is not None and not 1<=header_row<=MAX_SCAN_ROWS:raise ValueError('Строка заголовка должна быть от 1 до 10000.')
    with open_xlsx(path) as wb:
        sheets=[ws.title for ws in wb.worksheets]
        if not sheets:raise ValueError('В книге нет листов с ячейками.')
        if sheet is not None and sheet not in sheets:raise ValueError('Выбранный лист отсутствует в книге.')
        matches=[]
        for name in ([sheet] if sheet else sheets):
            try:header=find_header(wb[name],header_row=header_row)
            except ValueError:header=None
            if header:matches.append((name,header[0]))
        selected=sheet or (matches[0][0] if len(matches)==1 else sheets[0])
        ws=wb[selected]
        if (ws.max_row or 0)>MAX_SCAN_ROWS or (ws.max_column or 0)>MAX_COLUMNS:raise ValueError('Лист превышает 10000 строк или 256 столбцов.')
        row=header_row or next((n for name,n in matches if name==selected),1)
        values=next(ws.iter_rows(min_row=row,max_row=row,values_only=True),())
        columns,suggested=header_info(values)
        # Multiple plausible sheets require an explicit selection before parsing positions.
        ambiguous=sheet is None and len(matches)>1
        return {'sheets':sheets,'sheet':selected,'header_row':row,'columns':columns,'column':suggested,
                'requires_sheet_selection':ambiguous}
