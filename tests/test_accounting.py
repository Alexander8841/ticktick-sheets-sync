import copy
import json
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from datetime import datetime

from src import sync
from src.workbook import reference_rates, validate_log, repair_requests, canonical_formulas, lesson_amount


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.ref = [['Ученик', 'Длительность', 'Ставка'], ['Лиза', 1.5, 1800]]
        self.log = [['Дата', 'Ученик', 'Часы', 'Ставка', 'Сумма', 'Дата норм', 'Имя норм', 'ID', 'Ставка учёта'],
                    [46314.5, 'Лиза', 1.5, 1800, 2700, 46314, 'Лиза', 'task-1', 1800]]
        self.sheets = [{'properties': {'title': n, 'sheetId': i, 'gridProperties': {'rowCount': 200, 'columnCount': 20}}}
                       for i,n in enumerate(['Лог','Справочник','Дашборд','Календарная сетка'],1)]

    def test_historical_rate_does_not_have_to_equal_current_rate(self):
        self.ref[1][2] = 2200
        self.assertEqual(validate_log(self.log, reference_rates(self.ref)), [])

    def test_amount_mismatch_is_detected_without_formula_error(self):
        self.log[1][4] = 2600
        self.assertTrue(any('E2' in e for e in validate_log(self.log,reference_rates(self.ref))))

    def test_rounding_matches_google_sheets_at_half_cent(self):
        self.assertEqual(lesson_amount(1,1000.005),1000.01)
        self.log[1][4]=2700.01
        self.assertTrue(any('E2' in e for e in validate_log(self.log,reference_rates(self.ref))))

    def test_missing_snapshot_is_detected(self):
        self.log[1] = self.log[1][:8]
        self.assertTrue(validate_log(self.log,reference_rates(self.ref)))

    def test_duplicate_task_ids_are_detected(self):
        self.log.append(self.log[1][:])
        self.assertTrue(any('Task ID' in e for e in validate_log(self.log,reference_rates(self.ref))))

    def test_unknown_student_is_detected(self):
        self.log[1][1] = self.log[1][6] = 'Новый'
        self.assertTrue(any('справочнике' in e for e in validate_log(self.log,reference_rates(self.ref))))

    def test_invalid_duration_and_date_are_detected(self):
        self.log[1][0] = 'broken'
        self.log[1][2] = -1
        errors=validate_log(self.log,reference_rates(self.ref))
        self.assertTrue(any('A2' in e for e in errors))
        self.assertTrue(any('C2' in e for e in errors))

    def test_duplicate_reference_names_fail_preflight(self):
        self.ref.append(['Лиза',1,2000])
        with self.assertRaisesRegex(ValueError,'Дубликат'):
            reference_rates(self.ref)

    def test_nonfinite_or_text_reference_rates_fail(self):
        for rate in [0,-1,float('nan'),float('inf'),'1800',True]:
            with self.subTest(rate=rate):
                self.ref[1][2]=rate
                with self.assertRaises(ValueError):
                    reference_rates(self.ref)

    def test_migration_never_overwrites_existing_snapshot(self):
        self.ref[1][2] = 2200
        requests=repair_requests(self.sheets,self.log,self.ref)
        snapshots=[r for r in requests if r.get('updateCells',{}).get('start',{}).get('sheetId')==1 and r['updateCells']['start'].get('columnIndex')==8 and r['updateCells']['start'].get('rowIndex')==1]
        self.assertEqual(snapshots,[])

    def test_legacy_migration_uses_booked_rate_not_current_rate(self):
        self.ref[1][2]=2200
        self.log[1]=self.log[1][:8]
        requests=repair_requests(self.sheets,self.log,self.ref)
        snapshot=next(r['updateCells'] for r in requests if r.get('updateCells',{}).get('start',{}).get('sheetId')==1 and r['updateCells']['start'].get('columnIndex')==8 and r['updateCells']['start'].get('rowIndex')==1)
        self.assertEqual(snapshot['rows'][0]['values'][0]['userEnteredValue']['numberValue'],1800)

    def test_migration_refuses_to_invent_a_missing_historical_rate(self):
        self.log[1]=self.log[1][:8]
        self.log[1][3]='#N/A'
        with self.assertRaisesRegex(ValueError,'историческую'):
            repair_requests(self.sheets,self.log,self.ref)

    def test_small_grids_are_expanded_for_dynamic_students(self):
        for s in self.sheets:
            s['properties']['gridProperties']={'rowCount':45,'columnCount':11}
        refs=[self.ref[0]]+[[f'Ученик {i}',1,1000] for i in range(80)]
        requests=repair_requests(self.sheets,self.log,refs)
        updates=[r['updateSheetProperties']['properties']['gridProperties'] for r in requests if 'updateSheetProperties' in r]
        self.assertTrue(any(g.get('columnCount',0)>=80 for g in updates))
        self.assertTrue(any(g.get('rowCount',0)>=80 for g in updates))

    def test_unknown_task_fails_before_any_write(self):
        sh=Mock()
        sh.worksheet.return_value.get_all_values.return_value=self.ref
        cfg=SimpleNamespace(reference_worksheet='Справочник',log_worksheet='Лог')
        with self.assertRaisesRegex(ValueError,'отсутствует'):
            sync.sync_google_sheets([{'student':'Неизвестный','duration':1,'id':'unknown'}],sh,config=cfg)
        sh.batch_update.assert_not_called()
        sh.worksheet.return_value.batch_update.assert_not_called()

    def accounting_fixture(self):
        dash=[[] for _ in range(12)]
        dash[2]=['','','',2026,'',10]
        dash[5]=['',2700,'',0,'',1.5,'',1]
        dash[10]=['','Лиза','Активен',1800,1,1.5,0,2700]
        dash[11]=['','ИТОГО','','',1,1.5,0,2700]
        cal=[[] for _ in range(37)]
        cal[1]=['',46296]
        cal[2]=['','','','Лиза','Итого за день / месяц']
        cal[21]=['',46314,'',1.5,1.5]
        cal[34]=['','ИТОГО','',1.5,1.5]
        cal[36]=['','ВЫРУЧКА','',2700,2700]
        data={'Лог':self.log,'Справочник':self.ref,'Дашборд':dash,'Календарная сетка':cal,'Контроль':[[''],['','ОК']]}
        sh=Mock()
        sh.worksheet.side_effect=lambda name: SimpleNamespace(get_all_values=lambda **kwargs:data[name])
        cfg=SimpleNamespace(log_worksheet='Лог',reference_worksheet='Справочник',dashboard_worksheet='Дашборд')
        return sh,cfg,data

    def test_independent_audit_accepts_consistent_workbook(self):
        sh,cfg,_=self.accounting_fixture()
        self.assertEqual(sync.audit_accounting(sh,cfg),[])

    def test_independent_audit_detects_missing_calendar_lesson_with_correct_totals(self):
        sh,cfg,data=self.accounting_fixture()
        data['Календарная сетка'][21][3]=''
        self.assertTrue(any('D22' in e for e in sync.audit_accounting(sh,cfg)))

    def test_independent_audit_detects_wrong_student_detail_with_correct_grand_total(self):
        sh,cfg,data=self.accounting_fixture()
        data['Дашборд'][10][5]=1
        self.assertTrue(any('ученика' in e for e in sync.audit_accounting(sh,cfg)))

    def sync_fixture(self):
        sh,ws,ref=Mock(),Mock(),Mock()
        ws.get_all_values.return_value=self.log
        ref.get_all_values.return_value=self.ref
        sh.worksheet.side_effect=lambda name: ref if name=='Справочник' else ws
        sh.fetch_sheet_metadata.return_value={'sheets':[{'properties':{'title':'Test','sheetId':7,'gridProperties':{'rowCount':10,'columnCount':9}}}]}
        cfg=SimpleNamespace(log_worksheet='Лог',reference_worksheet='Справочник',academic_year_start='2026-09-01')
        task={'id':'task-1','student':'Лиза','duration':1.5,'datetime':datetime(2026,10,19,12)}
        return sh,ws,cfg,task

    def test_new_task_writes_id_and_booked_rate_in_same_batch(self):
        sh,ws,cfg,task=self.sync_fixture()
        new={**task,'id':'task-2','datetime':datetime(2026,10,20,12)}
        result=sync.sync_google_sheets([task,new],sh,worksheet_name='Test',config=cfg)
        self.assertEqual(result.added_count,1)
        writes=[v for call in ws.batch_update.call_args_list for v in call.args[0]]
        self.assertIn({'range':'H3:I3','values':[['task-2',1800]]},writes)
        sorts=[r['sortRange'] for call in sh.batch_update.call_args_list for r in call.args[0]['requests'] if 'sortRange' in r]
        self.assertEqual(sorts[0]['range']['endColumnIndex'],9)

    def test_reschedule_preserves_booked_rate_even_after_price_change(self):
        self.ref[1][2]=2200
        sh,ws,cfg,task=self.sync_fixture()
        task['datetime']=datetime(2026,10,19,14)
        sync.sync_google_sheets([task],sh,worksheet_name='Test',config=cfg)
        writes=[v for call in ws.batch_update.call_args_list for v in call.args[0]]
        self.assertFalse(any(v['range'].startswith('I') for v in writes))

    def test_reassigning_lesson_to_another_student_sets_new_rate(self):
        self.ref.append(['Тимофей',1.5,2000])
        sh,ws,cfg,task=self.sync_fixture()
        task['student']='Тимофей'
        sync.sync_google_sheets([task],sh,worksheet_name='Test',config=cfg)
        writes=[v for call in ws.batch_update.call_args_list for v in call.args[0]]
        self.assertIn({'range':'I2','values':[[2000]]},writes)

    def test_self_healing_does_not_clear_calculated_array_values(self):
        sh,ws=Mock(),Mock()
        ws.title='Лог'
        ws.row_count=200
        ws.get.return_value=[list(sync.LOG_CANONICAL_FORMULAS.values())]
        sh.fetch_sheet_metadata.return_value={'sheets':[{'data':[{'startRow':1,'startColumn':3,'rowData':[{'values':[{'effectiveValue':{'numberValue':1800}},{'effectiveValue':{'numberValue':2700}}]}]}]}]}
        self.assertEqual(sync.ensure_log_integrity(ws,sh,1),([],[]))
        ws.batch_clear.assert_not_called()

    def test_self_healing_only_clears_true_entered_obstructions(self):
        sh,ws=Mock(),Mock()
        ws.title='Лог'
        ws.row_count=200
        ws.get.return_value=[list(sync.LOG_CANONICAL_FORMULAS.values())]
        sh.fetch_sheet_metadata.return_value={'sheets':[{'data':[{'startRow':1,'startColumn':3,'rowData':[{'values':[{'effectiveValue':{'numberValue':1800}},{'userEnteredValue':{'stringValue':'stray'}}]}]}]}]}
        _,cleared=sync.ensure_log_integrity(ws,sh,1)
        self.assertEqual(cleared,['E2'])
        ws.batch_clear.assert_called_once_with(['E2'])


if __name__=='__main__':
    unittest.main()
