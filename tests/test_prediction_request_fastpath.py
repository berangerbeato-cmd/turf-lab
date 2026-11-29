"""Regression tests for the on-demand V4 race identity gate."""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from scripts.run_prediction_request import resolve_quote_race


class RequestRaceMappingTest(unittest.TestCase):
    def setUp(self):
        now=datetime.now(timezone.utc)
        self.day=now.date().isoformat()
        start=int((now+timedelta(minutes=20)).timestamp()*1000)
        self.programme={'reunions':[
            {'numOfficiel':r,'pays':{'code':'FRA'},'courses':[
                {'numOrdre':5,'discipline':'ATTELE','heureDepart':start}]}
            for r in (13,14)]}
        self.board={'race_id':f'{self.day}_R13C5','verified':True,
                    'operator':'ZEturf','source_evidence':'test fixture',
                    'observed_at':(now-timedelta(minutes=1)).isoformat(),
                    'quotes':[{'number':1,'name':'MORESCA','decimal_odds':2.3},
                              {'number':2,'name':'MAHARAJAH','decimal_odds':7.4}]}

    def resolve(self, board):
        def participants(day,r,c,endpoint):
            names=('KID BLACK','HARDI') if r==13 else ('MORESCA','MAHARAJAH')
            return {'participants':[{'numPmu':i,'nom':n,'statut':'PARTANT'}
                                    for i,n in enumerate(names,1)]}
        def live(day,m,c,p,now):
            return {'race_id':f"{day}_R{m['numOfficiel']}C{c['numOrdre']}",
                    'venue':'TEST','participants':p}
        with patch('turf_lab.evidence.EvidenceStore') as store, patch(
                'scripts.shadow_connections.live_record',side_effect=live):
            store.return_value.programme.return_value=self.programme
            store.return_value.race.side_effect=participants
            return resolve_quote_race({'quotes':board},[self.day,'13','5'],'unused')

    def test_operator_meeting_is_corrected_by_complete_field(self):
        board=copy.deepcopy(self.board)
        values,mapping=self.resolve(board)
        self.assertEqual(values,[self.day,'14','5'])
        self.assertEqual(board['race_id'],f'{self.day}_R14C5')
        self.assertEqual(board['observed_at'],self.board['observed_at'])
        self.assertEqual(mapping['operator_race_id'],self.board['race_id'])
        self.assertEqual(mapping['matched_active_runners'],2)

    def test_mismatch_blocks_before_history_calculation(self):
        board=copy.deepcopy(self.board)
        board['quotes'][1]['name']='UNKNOWN HORSE'
        with self.assertRaisesRegex(ValueError,'No unique verified PMU race'):
            self.resolve(board)

    def test_unverified_board_blocks(self):
        board=copy.deepcopy(self.board)
        board['verified']=False
        with self.assertRaisesRegex(ValueError,'Unverified quote field'):
            self.resolve(board)

    def test_without_quotes_keeps_explicit_request(self):
        values=[self.day,'13','5']
        self.assertEqual(resolve_quote_race({},values,'unused'),(values,None))


if __name__=='__main__':
    unittest.main()
