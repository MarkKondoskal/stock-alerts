import sys
from pathlib import Path
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'web'))
import account_public as public
import app
from private_holdings import private_snapshot

class PublicPricesDrivers(unittest.TestCase):
    def setUp(self): public._CACHE.clear()

    def test_price_matches_private_in_every_mode_without_quantity(self):
        us={'positions':[{'ticker':'X','quantity':2,'average_cost_per_share':100,'cost_currency':'USD'}], 'transactions':[]}
        dk={'positions':[{'ticker':'X','quantity':1,'average_cost_per_share':650,'cost_currency':'DKK'}], 'transactions':[]}
        for account in ('us','dk','combined'):
            for currency in ('USD','DKK'):
                for etfs in (False,True):
                    with patch.object(public,'_quote_prices',return_value=({'X':150},6.5)), patch('private_holdings._quote_prices',return_value=({'X':150},6.5)):
                        row=public.snapshot(us,dk,account,currency,etfs)['holdings'][0]
                        private=private_snapshot(us,dk,account,currency,etfs)['holdings'][0]
                    self.assertEqual(row['current_price'],private['current_price'])
                    self.assertNotIn('quantity',row)
                    self.assertNotIn('market_value',row)

    def test_missing_quote_is_unavailable_not_zero(self):
        with patch.object(public,'_quote_prices',return_value=({},6.5)):
            result=public.snapshot({'positions':[{'ticker':'X','quantity':1,'average_cost_per_share':10,'cost_currency':'USD'}]}, {},'us')
        self.assertIsNone(result['holdings'][0]['current_price'])

    def test_older_prepared_holdings_use_only_safe_private_price(self):
        prepared={'holdings':[{'ticker':'X','cost_per_share':10,'return_since_cost_pct':20}]}
        private={'holdings':[{'ticker':'X','current_price':12,'average_cost_per_share':10,'return_since_cost_pct':20,'quantity':999,'market_value':11988}]}
        with patch.object(app,'_prepared_bundle',return_value={}),patch('prepared.select',side_effect=[prepared,private]):
            result=app._prepared_result('public','us:USD:0',{}, {})
        self.assertEqual(result['holdings'][0]['current_price'],12)
        self.assertNotIn('quantity',result['holdings'][0])

    def test_empty_prepared_drivers_retry_current_inputs_for_same_selection(self):
        prepared={'performance':[{'date':'2026-01-01','value':0},{'date':'2026-01-02','value':10}], 'drivers':[], 'drivers_note':'Unavailable'}
        fresh={'drivers':[{'ticker':'X','contribution_pp':10}],'drivers_note':'Verified'}
        with patch.object(app,'_prepared_bundle',return_value={}),patch('prepared.select',return_value=prepared),patch('performance_drivers.drivers',return_value=fresh) as recalc:
            result=app._prepared_result('analytics','dk:DKK:1:1M',{}, {})
        self.assertEqual(result['drivers'],fresh['drivers'])
        self.assertEqual(recalc.call_args.args[1:4],('dk','DKK',True))

if __name__=='__main__': unittest.main()
