"""Presentation labels for downloaded user tables."""
import json
LABELS={'row':'Строка','sheet':'Исходный лист','request':'Исходная позиция','status':'Статус','reason':'Пояснение','family':'Вид трубы','diameter':'Диаметр, мм','wall':'Стенка, мм','strength':'Прочность','group':'Группа','manufacturing':'Изготовление','connection':'Соединение','standards':'Стандарты','requirements':'Требования','rank':'Место','candidate':'Предложенная замена','source':'Источник','score':'Оценка','changes':'Изменения атрибутов','steel_grades':'Марки стали','coatings':'Покрытия','insulation':'Изоляция'}
STATUSES={'low_confidence':'Нужна проверка','not_found':'Не найдено','ok':'Автоподтверждено'}
REASONS={'auto_accepted_validation_threshold':'Выбрано автоматически по порогу validation; техническая допустимость и наличие не подтверждены.','conflicting_designation_strength':'Противоречивые группы прочности в обозначении.','conflicting_designation_family':'Вид трубы противоречит обозначению соединения.','manual_review_required':'Сравните атрибуты и требования перед выбором замены.','no_candidates':'Подходящие варианты не найдены.','unknown_family':'Не удалось определить вид трубы.','size_missing':'Не найдены диаметр и стенка.','invalid_size':'Диаметр и стенка должны быть положительными.','negative_size':'В записи обнаружен отрицательный размер.','ambiguous_size':'Основной размер указан неоднозначно.','empty_or_nontext_input':'Пустое или нетекстовое наименование.','nontext_input':'Вместо наименования записано нетекстовое значение.','formula_input':'Вместо наименования записана формула.','excel_cell_error':'Ошибка в ячейке исходного файла.','row_processing_error':'Не удалось обработать строку.'}
def readable(value,key=''):
    if value is None:return ''
    if key=='status':return STATUSES.get(value,value)
    if key=='reason':return REASONS.get(value,value)
    if key=='source':return {'history':'Из истории','generated':'Собран по шаблону','new_combination_hypothesis':'Новое сочетание —требует проверки'}.get(value,value)
    if key=='changes' and isinstance(value,dict):
        return '; '.join(f"{LABELS.get(k,k)}: {v.get('request','')} → {v.get('candidate','')}" for k,v in value.items())
    if isinstance(value,(list,tuple)):return '; '.join(map(str,value))
    if isinstance(value,dict):return json.dumps(value,ensure_ascii=False)
    if key=='score':return f'{value:.4f}'.replace('.',',')
    return value
