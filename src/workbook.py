"""Canonical workbook formulas and independent accounting checks.

Inputs: Log A:C/H:I, reference A:C/E/H:I, dashboard D3/F3.
Log I is the immutable booked hourly rate, not the current reference rate.
"""
import math
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP


LOG_FORMULAS = {
    'D1': '={"Ставка (₽/ч)"; MAP(A2:A; I2:I; LAMBDA(a; i; IF(a=""; ""; IF(AND(ISNUMBER(i); i>0); i; NA()))))}',
    'E1': '={"Сумма (₽)"; MAP(A2:A; C2:C; D2:D; LAMBDA(a; c; d; IF(a=""; ""; IF(AND(ISNUMBER(c); c>0); ROUND(c*d; 2); NA()))))}',
    'F1': '={"Дата (норм.)"; MAP(A2:A; LAMBDA(a; IF(a=""; ""; IF(ISNUMBER(a); INT(a); IFERROR(INT(VALUE(a)); NA())))))}',
    'G1': '={"Ученик (норм.)"; MAP(B2:B; LAMBDA(b; IF(b=""; ""; TRIM(b))))}',
}

# One shared student list, including archived students with lessons and unknown
# manual names. The latter remain visible and are flagged by the control sheet.
STUDENTS = '''cur_start; DATE($D$3; $F$3; 1);
next_start; EDATE(cur_start; 1);
rn; 'Справочник'!A2:A;
ls; 'Лог'!G2:G;
ld; 'Лог'!F2:F;
names; UNIQUE(VSTACK(IFNA(FILTER(rn; rn<>""; 'Справочник'!H2:H="Активен"); ""); IFNA(FILTER(ls; ls<>""; ld>=cur_start; ld<next_start); "")));
st; IFNA(FILTER(names; names<>""); "");'''

DASHBOARD = '=LET(' + STUDENTS + '''
status; MAP(st; LAMBDA(s; IF(s=""; ""; IFNA(VLOOKUP(s; 'Справочник'!A2:H; 8; FALSE); "Нет в справочнике"))));
rate; MAP(st; LAMBDA(s; IF(s=""; ""; IFNA(VLOOKUP(s; 'Справочник'!A2:H; 3; FALSE); ""))));
cnt; MAP(st; LAMBDA(s; IF(s=""; 0; COUNTIFS(ls; s; ld; ">="&cur_start; ld; "<"&next_start; 'Лог'!C2:C; ">0"))));
hrs; MAP(st; LAMBDA(s; IF(s=""; 0; SUMIFS('Лог'!C2:C; ls; s; ld; ">="&cur_start; ld; "<"&next_start))));
rev; MAP(st; LAMBDA(s; IF(s=""; 0; SUMIFS('Лог'!E2:E; ls; s; ld; ">="&cur_start; ld; "<"&next_start))));
ph; MAP(st; status; LAMBDA(s; z; IF(z="Активен"; VLOOKUP(s; 'Справочник'!A2:H; 6; FALSE)*4; 0)));
pr; MAP(st; status; LAMBDA(s; z; IF(z="Активен"; VLOOKUP(s; 'Справочник'!A2:H; 7; FALSE); 0)));
pct; MAP(rev; pr; LAMBDA(f; p; IF(p>0; f/p; "")));
share; MAP(rev; LAMBDA(f; IF(SUM(rev)>0; f/SUM(rev); 0)));
VSTACK(HSTACK(st; status; rate; cnt; hrs; ph; rev; pr; pct; share);
HSTACK("ИТОГО"; ""; ""; SUM(cnt); SUM(hrs); SUM(ph); SUM(rev); SUM(pr); IF(SUM(pr)>0; SUM(rev)/SUM(pr); ""); IF(SUM(rev)>0; 1; 0))))'''

CALENDAR = '''=LET(
st; IFNA(FILTER('Дашборд'!B11:B; 'Дашборд'!B11:B<>""; 'Дашборд'!B11:B<>"ИТОГО"); "");
m; $B$2; n; ROWS(st);
body; MAKEARRAY(34; n+1; LAMBDA(r; c; LET(
student; INDEX(st; MIN(c; n)); total; c=n+1;
day; m+r-1;
IF(r<=31;
 IF(day>=EDATE(m;1); ""; LET(h; IF(total;
 SUMIFS('Лог'!C2:C; 'Лог'!F2:F; day);
 SUMIFS('Лог'!C2:C; 'Лог'!F2:F; day; 'Лог'!G2:G; student)); IF(h=0; ""; h)));
 IF(r=32;
 IF(total; SUMIFS('Лог'!C2:C; 'Лог'!F2:F; ">="&m; 'Лог'!F2:F; "<"&EDATE(m;1));
 SUMIFS('Лог'!C2:C; 'Лог'!G2:G; student; 'Лог'!F2:F; ">="&m; 'Лог'!F2:F; "<"&EDATE(m;1)));
 IF(r=33; IF(total; ""; IFNA(VLOOKUP(student; 'Справочник'!A2:C; 3; FALSE); ""));
 IF(total; SUMIFS('Лог'!E2:E; 'Лог'!F2:F; ">="&m; 'Лог'!F2:F; "<"&EDATE(m;1));
 SUMIFS('Лог'!E2:E; 'Лог'!G2:G; student; 'Лог'!F2:F; ">="&m; 'Лог'!F2:F; "<"&EDATE(m;1))))))
)));
VSTACK(HSTACK(TOROW(st); "Итого за день / месяц"); body))'''


def canonical_formulas():
    criteria = "'Лог'!F2:F; \">=\"&DATE($D$3;$F$3;1); 'Лог'!F2:F; \"<\"&EDATE(DATE($D$3;$F$3;1);1)"
    plan = "SUMIF('Справочник'!H2:H;\"Активен\";'Справочник'!G2:G)"
    return {
        'Лог': {**LOG_FORMULAS, 'I1': 'Ставка при учёте (₽/ч)'},
        'Справочник': {
            'D1': '={"Стоимость урока (₽)"; MAP(A2:A; B2:B; C2:C; LAMBDA(a;b;c; IF(a="";"";IF(AND(ISNUMBER(b);b>0;ISNUMBER(c);c>0);ROUND(b*c;2);NA()))))}',
            'F1': '={"Часов в нед. (план)"; MAP(A2:A; B2:B; E2:E; LAMBDA(a;b;e; IF(a="";"";IF(AND(ISNUMBER(b);b>0;ISNUMBER(e);e>=0);b*e;NA()))))}',
            'G1': '={"План выручки (4 недели, ₽)"; MAP(A2:A; F2:F; C2:C; LAMBDA(a;f;c; IF(a="";"";ROUND(f*c*4;2))))}',
            'L1': 'План активных учеников (4 недели)',
            'L2': 'Занятий в неделю', 'M2': '=SUMIF(H2:H;"Активен";E2:E)',
            'L3': 'Часов в неделю', 'M3': '=SUMIF(H2:H;"Активен";F2:F)',
            'L4': 'Выручка за 4 недели', 'M4': '=SUMIF(H2:H;"Активен";G2:G)',
        },
        'Дашборд': {
            'B11': DASHBOARD,
            'D10': 'Ставка сейчас (₽/ч)',
            'B6': '=SUMIFS(\'Лог\'!E2:E; '+criteria+')',
            'F6': '=SUMIFS(\'Лог\'!C2:C; '+criteria+')',
            'H6': '=COUNTIFS('+criteria+'; \'Лог\'!C2:C; ">0")',
            'D6': '=IF('+plan+'>0;B6/('+plan+');0)',
            'B7': '="План (4 недели): "&TEXT('+plan+';"# ##0 ₽")',
            'D7': '="Разница: "&TEXT(B6-('+plan+');"+# ##0 ₽;-# ##0 ₽;0 ₽")',
            'F7': '="План (4 недели): "&TEXT(SUMIF(\'Справочник\'!H2:H;"Активен";\'Справочник\'!F2:F)*4;"0.0")&" ч"',
            'M12': '1. Синхронизация', 'N12': 'Занятия поступают из приложения TickTick. Длительность берётся из времени начала и окончания.',
            'M13': '2. Исторические ставки', 'N13': 'Ставка занятия фиксируется в столбце I журнала. Изменение справочника влияет на новые записи.',
            'M14': '3. Период', 'N14': 'Год и месяц выбираются здесь, в D3 и F3. Календарная сетка использует тот же период.',
            'M15': '4. Новые ученики', 'N15': 'Добавьте ученика в пустую строку справочника. Расчёты расширяются автоматически.',
            'M16': '5. Проверка', 'N16': 'Перед использованием итогов проверьте лист «Контроль»: статус должен быть ОК.',
        },
        'Календарная сетка': {
            'B2': "=DATE('Дашборд'!D3;'Дашборд'!F3;1)",
            'B4': '=MAP(SEQUENCE(31);LAMBDA(d;IF(d<=DAY(EOMONTH($B$2;0));$B$2+d-1;"")))',
            'C4': '=MAP(B4:B34;LAMBDA(d;IF(d="";"";TEXT(d;"ddd"))))',
            'D3': CALENDAR,
            'B36': 'ТЕКУЩАЯ СТАВКА (₽/ч)',
        },
    }


def reference_rates(rows):
    """Reject ambiguous or invalid lookup inputs before changing the log."""
    rates = {}
    seen = set()
    for row in rows[1:]:
        if not row or not row[0] or str(row[0]).upper().startswith('ИТОГО'):
            continue
        name = str(row[0]).strip()
        if name != str(row[0]):
            raise ValueError(f'Пробелы по краям имени в справочнике: {name}')
        if name.casefold() in seen:
            raise ValueError(f'Дубликат ученика в справочнике: {name}')
        seen.add(name.casefold())
        rate = row[2] if len(row) > 2 else None
        if not valid_number(rate) or rate <= 0:
            raise ValueError(f'Некорректная ставка в справочнике: {name}')
        rates[name] = rate
    return rates


def valid_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def lesson_amount(hours, rate):
    return float((Decimal(str(hours))*Decimal(str(rate))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def validate_log(rows, rates):
    """Check raw accounting, independently of formula error strings."""
    errors = []
    ids = Counter(str(r[7]).strip() for r in rows[1:] if len(r)>7 and r[7])
    for tid, count in ids.items():
        if count > 1:
            errors.append(f'Повтор Task ID: {tid}')
    for number, row in enumerate(rows[1:], 2):
        if not any(v not in ('', None) for v in row):
            continue
        if len(row) < 9:
            errors.append(f'Лог, строка {number}: нет сохранённой ставки')
            continue
        date, name, duration, rate, amount, normal_date, normal_name, tid, booked_rate = row[:9]
        if not valid_number(date) or not 30000 <= date <= 100000:
            errors.append(f'Лог A{number}: неверная дата')
        elif normal_date != math.floor(date):
            errors.append(f'Лог F{number}: неверная нормализованная дата')
        if str(name).strip() not in rates:
            errors.append(f'Лог B{number}: ученик отсутствует в справочнике')
        if normal_name != str(name).strip():
            errors.append(f'Лог G{number}: имя не соответствует исходному')
        if not valid_number(duration) or duration <= 0:
            errors.append(f'Лог C{number}: неверная длительность')
        if not valid_number(booked_rate) or booked_rate <= 0 or rate != booked_rate:
            errors.append(f'Лог I{number}: неверная сохранённая ставка')
        elif valid_number(duration) and (not valid_number(amount) or abs(amount-lesson_amount(duration,booked_rate)) > .005):
            errors.append(f'Лог E{number}: сумма не равна длительности × ставке')
    return errors


def control_rows():
    checks = [
        ('Ошибки вычислений в журнале', '=SUM(ARRAYFORMULA(N(ISERROR(\'Лог\'!A2:I))))'),
        ('Неизвестные ученики', '=SUM(ARRAYFORMULA(N((\'Лог\'!B2:B<>"")*(COUNTIF(\'Справочник\'!A2:A;\'Лог\'!G2:G)=0))))'),
        ('Дубли Task ID', '=IFERROR(COUNTA(FILTER(\'Лог\'!H2:H;\'Лог\'!H2:H<>""))-COUNTUNIQUE(FILTER(\'Лог\'!H2:H;\'Лог\'!H2:H<>""));0)'),
        ('Дубли имён в справочнике', '=IFERROR(COUNTA(FILTER(\'Справочник\'!A2:A;\'Справочник\'!A2:A<>""))-COUNTUNIQUE(ARRAYFORMULA(LOWER(TRIM(FILTER(\'Справочник\'!A2:A;\'Справочник\'!A2:A<>"")))));0)'),
        ('Нет сохранённой положительной ставки', '=SUM(ARRAYFORMULA(N((\'Лог\'!A2:A<>"")*IFERROR((ISNUMBER(\'Лог\'!I2:I)*(\'Лог\'!I2:I>0))=0;TRUE))))'),
        ('Неверная длительность', '=SUM(ARRAYFORMULA(N((\'Лог\'!A2:A<>"")*IFERROR((ISNUMBER(\'Лог\'!C2:C)*(\'Лог\'!C2:C>0))=0;TRUE))))'),
        ('Разница часов: сводка и журнал', '=ABS(IFERROR(SUM(FILTER(\'Дашборд\'!F11:F;\'Дашборд\'!B11:B<>"ИТОГО"));0)-\'Дашборд\'!F6)'),
        ('Разница выручки: сводка и журнал', '=ABS(IFERROR(SUM(FILTER(\'Дашборд\'!H11:H;\'Дашборд\'!B11:B<>"ИТОГО"));0)-\'Дашборд\'!B6)'),
        ('Разница уроков: сводка и журнал', '=ABS(IFERROR(SUM(FILTER(\'Дашборд\'!E11:E;\'Дашборд\'!B11:B<>"ИТОГО"));0)-\'Дашборд\'!H6)'),
        ('Разница часов: сетка и журнал', '=ABS(SUM(\'Календарная сетка\'!35:35)/2-\'Дашборд\'!F6)'),
        ('Разница выручки: сетка и журнал', '=ABS(SUM(\'Календарная сетка\'!37:37)/2-\'Дашборд\'!B6)'),
        ('Разница периода', '=ABS(\'Календарная сетка\'!B2-DATE(\'Дашборд\'!D3;\'Дашборд\'!F3;1))'),
        ('Нет основной формулы сетки', '=N(NOT(ISFORMULA(\'Календарная сетка\'!D3)))'),
        ('Нет основной формулы сводки', '=N(NOT(ISFORMULA(\'Дашборд\'!B11)))'),
        ('Ошибки вычислений в справочнике', '=SUM(ARRAYFORMULA(N(ISERROR(\'Справочник\'!A2:H))))'),
        ('Ошибки вычислений в сводке', '=SUM(ARRAYFORMULA(N(ISERROR(\'Дашборд\'!B11:K))))'),
        ('Ошибки вычислений в сетке', '=SUM(ARRAYFORMULA(N(ISERROR(\'Календарная сетка\'!3:37))))'),
        ('Исходная дата не является числом', '=SUM(ARRAYFORMULA(N((\'Лог\'!A2:A<>"")*(ISNUMBER(\'Лог\'!A2:A)=FALSE))))'),
        ('Имена с пробелами по краям', '=SUM(ARRAYFORMULA(N((\'Справочник\'!A2:A<>"")*(\'Справочник\'!A2:A<>TRIM(\'Справочник\'!A2:A)))))'),
        ('Неизвестный статус ученика', '=SUM(ARRAYFORMULA(N((\'Справочник\'!A2:A<>"")*(\'Справочник\'!H2:H<>"Активен")*(\'Справочник\'!H2:H<>"Архив"))))'),
    ]
    return [['ПРОВЕРКА СОГЛАСОВАННОСТИ', '', 'Отклонение (норма: 0)'],
            ['Статус', f'=IF(IFERROR(SUM(C5:C{len(checks)+4});1)<1/200;"ОК";"ЕСТЬ ОШИБКИ")', ''],
            ['Проверки относятся к выбранному месяцу, кроме проверок исходных данных.', '', ''],
            ['', '', '']] + [[label, '', f'=IFERROR(({formula[1:]});1)'] for label, formula in checks]


def cell_update(sheet_id, address, value):
    import re
    letters, number = re.fullmatch(r'([A-Z]+)(\d+)', address).groups()
    col = 0
    for char in letters:
        col = col*26 + ord(char)-64
    v = ({'formulaValue': value} if isinstance(value, str) and value.startswith('=') else
         {'numberValue': value} if isinstance(value, (float, int)) else {'stringValue': value})
    return {'updateCells': {'start': {'sheetId': sheet_id, 'rowIndex': int(number)-1, 'columnIndex': col-1},
                            'rows': [{'values': [{'userEnteredValue': v}]}], 'fields': 'userEnteredValue'}}


def repair_requests(sheets, log_values, reference_values):
    """Rebuild only owned computed regions; retain all accounting inputs."""
    props = {s['properties']['title']: s['properties'] for s in sheets}
    requests = []
    if 'Контроль' not in props:
        used = {p['sheetId'] for p in props.values()}
        new_id = next(i for i in range(900100, 901100) if i not in used)
        props['Контроль'] = {'sheetId': new_id, 'title': 'Контроль', 'gridProperties': {'rowCount': 50, 'columnCount': 5}}
        requests.append({'addSheet': {'properties': props['Контроль']}})
    rates = reference_rates(reference_values)
    required = len(rates) + len(log_values) + 10
    for name in ['Дашборд', 'Календарная сетка']:
        p = props[name]
        dimension = 'columnCount' if name == 'Календарная сетка' else 'rowCount'
        target = max(p['gridProperties'][dimension], required)
        if target != p['gridProperties'][dimension]:
            requests.append({'updateSheetProperties': {'properties': {'sheetId': p['sheetId'], 'gridProperties': {dimension: target}}, 'fields': 'gridProperties.'+dimension}})
    # A snapshot is filled once, never replaced by a later reference edit.
    for i, row in enumerate(log_values[1:], 2):
        if not row or not row[0]:
            continue
        if len(row)>8 and row[8] not in ('', None):
            continue
        rate = row[3] if len(row)>3 else None
        if not valid_number(rate) or rate <= 0:
            raise ValueError(f'Нельзя восстановить историческую ставку строки {i}')
        requests.append(cell_update(props['Лог']['sheetId'], f'I{i}', rate))
    def clear(name, r0, r1, c0, c1):
        requests.append({'updateCells': {'range': {'sheetId': props[name]['sheetId'], 'startRowIndex': r0, 'endRowIndex': r1, 'startColumnIndex': c0, 'endColumnIndex': c1}, 'fields': 'userEnteredValue'}})
    for name, r0, r1, c0, c1 in [('Дашборд', 10, props['Дашборд']['gridProperties']['rowCount'], 1, 11), ('Справочник', 1, props['Справочник']['gridProperties']['rowCount'], 0, 9)]:
        requests.append({'unmergeCells': {'range': {'sheetId': props[name]['sheetId'], 'startRowIndex': r0, 'endRowIndex': r1, 'startColumnIndex': c0, 'endColumnIndex': c1}}})
    # Clear anchors and spills together. Never infer user-entered cells from
    # values.get(FORMULA), which also returns calculated spill values.
    clear('Лог', 0, props['Лог']['gridProperties']['rowCount'], 3, 7)
    for col in [3, 5, 6]:
        clear('Справочник', 0, props['Справочник']['gridProperties']['rowCount'], col, col+1)
    for i, row in enumerate(reference_values[1:], 1):
        if row and str(row[0]).upper().startswith('ИТОГО'):
            clear('Справочник', i, i+1, 0, 9)
    clear('Дашборд', 10, props['Дашборд']['gridProperties']['rowCount'], 1, 11)
    clear('Календарная сетка', 2, 37, 3, props['Календарная сетка']['gridProperties']['columnCount'])
    clear('Календарная сетка', 3, 34, 1, 3)
    for name, cells in canonical_formulas().items():
        for address, value in cells.items():
            requests.append(cell_update(props[name]['sheetId'], address, value))
    requests.append({'setDataValidation': {'range': {'sheetId': props['Календарная сетка']['sheetId'], 'startRowIndex': 1, 'endRowIndex': 2, 'startColumnIndex': 1, 'endColumnIndex': 2}}})
    requests.append({'setDataValidation': {'range': {'sheetId': props['Лог']['sheetId'], 'startRowIndex': 1, 'startColumnIndex': 1, 'endColumnIndex': 2}, 'rule': {'condition': {'type': 'ONE_OF_RANGE', 'values': [{'userEnteredValue': "='Справочник'!$A$2:$A"}]}, 'strict': True, 'showCustomUi': True}}})
    for i, row in enumerate(control_rows(), 1):
        for j, value in enumerate(row):
            requests.append(cell_update(props['Контроль']['sheetId'], f'{chr(65+j)}{i}', value))
    return requests
