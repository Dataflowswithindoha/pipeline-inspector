"""Independent expected-outcome tests for M1.2; run with --engine duckdb or sqlite."""
import argparse
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = 'duckdb'
TS = '2026-01-01 10:00:00'
LATER = '2026-01-01 11:00:00'
TABLES = ('customers','orders','order_items','payments','refunds')

def connect():
    if ENGINE == 'duckdb':
        import duckdb
        return duckdb.connect(':memory:')
    return sqlite3.connect(':memory:')

def script(c, name):
    sql = (ROOT / 'sql' / name).read_text(encoding='utf-8')
    (c.execute if ENGINE == 'duckdb' else c.executescript)(sql)

class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.c = connect()
        self.addCleanup(self.c.close)
        script(self.c, '01_schema.sql')
        script(self.c, '04_record_validation.sql')

    def rows(self, entity, rows):
        if rows:
            placeholders = ','.join('?' for _ in rows[0])
            self.c.executemany(f'INSERT INTO raw_{entity} VALUES ({placeholders})', rows)

    def decisions(self):
        result = self.c.execute(
            'SELECT entity, ingest_id, disposition, canonical_ingest_id FROM record_decisions'
        ).fetchall()
        self.assertEqual(len(result), len({(e,i) for e,i,_,_ in result}))
        return {(e,i):(state,canonical) for e,i,state,canonical in result}

    def findings(self):
        rows = self.c.execute('SELECT entity, ingest_id, rule_code FROM record_rule_findings').fetchall()
        self.assertEqual(len(rows), len(set(rows)))
        return set(rows)

    def assert_accounted(self):
        decisions = self.decisions()
        keys = {(table, i) for table in TABLES for (i,) in self.c.execute(
            f'SELECT ingest_id FROM raw_{table}'
        ).fetchall()}
        self.assertEqual(set(decisions), keys)
        for (entity, ingest_id), (state, canonical) in decisions.items():
            self.assertIn(state, ('ACCEPTED','SUPPRESSED','QUARANTINED'))
            if state == 'SUPPRESSED':
                self.assertNotEqual(ingest_id, canonical)
                self.assertEqual(decisions[(entity,canonical)], ('ACCEPTED',canonical))
            elif state == 'ACCEPTED':
                self.assertEqual(canonical, ingest_id)
            else:
                self.assertIsNone(canonical)
        bad = self.c.execute('SELECT COUNT(*) FROM published_order_metrics').fetchone()[0]
        self.assertEqual(bad, 0)

    def parent_chain(self):
        self.rows('customers', [(1,10,'A',TS)])
        self.rows('orders', [(1,100,10,'PAID','USD',TS,TS)])

    def test_original_fixture(self):
        script(self.c, '02_fixture.sql')
        expected = [
            ('customers',2,2,0,0),
            ('order_items',8,6,0,2),
            ('orders',8,5,1,2),
            ('payments',8,5,1,2),
            ('refunds',3,1,0,2),
        ]
        self.assertEqual(self.c.execute('SELECT * FROM record_accountability ORDER BY entity').fetchall(), expected)
        actual = self.decisions()
        quarantined = {('orders',2),('orders',7),('order_items',3),('order_items',7),
                       ('payments',3),('payments',7),('refunds',2),('refunds',3)}
        suppressed = {('orders',6):1,('payments',6):4}
        for key,(state,canonical) in actual.items():
            if key in quarantined:
                self.assertEqual((state,canonical), ('QUARANTINED',None))
            elif key in suppressed:
                self.assertEqual((state,canonical), ('SUPPRESSED',suppressed[key]))
            else:
                self.assertEqual((state,canonical), ('ACCEPTED',key[1]))
        self.assertEqual(self.findings(), {
            ('order_items',3,'INVALID_UNIT_PRICE'),('order_items',3,'ORDER_NOT_ACCEPTED'),
            ('order_items',7,'INVALID_QUANTITY'),('order_items',7,'ORDER_NOT_FOUND'),
            ('orders',2,'CONFLICTING_PAYLOAD'),('orders',7,'CONFLICTING_PAYLOAD'),
            ('payments',3,'ORDER_NOT_ACCEPTED'),('payments',7,'ORDER_NOT_FOUND'),
            ('refunds',2,'CUMULATIVE_REFUNDS_EXCEED_PAYMENT'),
            ('refunds',2,'REFUND_EXCEEDS_PAYMENT'),('refunds',3,'PAYMENT_NOT_FOUND')
        })
        self.assert_accounted()
        self.assertEqual(self.c.execute(
            'SELECT order_id FROM accepted_orders ORDER BY order_id').fetchall(),
            [(1001,),(1003,),(1004,),(1005,),(1006,)])
        # Missing payment is a reconciliation issue later, never a synthetic record.
        self.assertEqual(self.c.execute(
            'SELECT COUNT(*) FROM accepted_payments WHERE order_id=1005').fetchone()[0],0)

    def test_retries_tie_break_and_invalid_retry(self):
        self.parent_chain()
        rows = [(3,700,100,1000,TS),(2,700,100,1000,TS),(1,700,100,1000,LATER),
                (4,701,100,None,TS),(5,701,100,None,LATER)]
        self.rows('payments', rows)
        expected = {('payments',1):('SUPPRESSED',2),('payments',2):('ACCEPTED',2),
                    ('payments',3):('SUPPRESSED',2),('payments',4):('QUARANTINED',None),
                    ('payments',5):('QUARANTINED',None)}
        result = self.decisions()
        for key,state in expected.items(): self.assertEqual(result[key],state)
        self.c.execute('DELETE FROM raw_payments')
        self.rows('payments', list(reversed(rows)))
        self.assertEqual(self.decisions(),result)
        self.assert_accounted()

    def test_conflict_propagates_through_relationships(self):
        self.parent_chain()
        self.rows('customers',[(2,10,'Conflicting name',LATER)])
        self.rows('order_items',[(1,500,100,1,1000,TS)])
        self.rows('payments',[(1,700,100,1000,TS)])
        self.rows('refunds',[(1,900,700,100,TS)])
        self.assertTrue(all(state=='QUARANTINED' for state,_ in self.decisions().values()))
        self.assertEqual(self.findings(), {
            ('customers',1,'CONFLICTING_PAYLOAD'),('customers',2,'CONFLICTING_PAYLOAD'),
            ('orders',1,'CUSTOMER_NOT_ACCEPTED'),('order_items',1,'ORDER_NOT_ACCEPTED'),
            ('payments',1,'ORDER_NOT_ACCEPTED'),('refunds',1,'PAYMENT_NOT_ACCEPTED')
        })
        self.assert_accounted()

    def test_cumulative_refunds_and_duplicate_refund(self):
        self.parent_chain()
        self.rows('payments',[(1,700,100,10000,TS),(2,701,100,4000,TS)])
        self.rows('refunds',[(1,900,700,6000,TS),(2,901,700,5000,TS),
                            (3,900,700,6000,LATER),
                            (4,902,701,3000,TS),(5,903,701,1000,TS),
                            (6,902,701,3000,LATER)])
        result=self.decisions()
        for i in (1,2,3):
            self.assertEqual(result[('refunds',i)],('QUARANTINED',None))
        for i in (4,5):
            self.assertEqual(result[('refunds',i)],('ACCEPTED',i))
        self.assertEqual(result[('refunds',6)],('SUPPRESSED',4))
        self.assertEqual(self.findings(), {('refunds',i,'CUMULATIVE_REFUNDS_EXCEED_PAYMENT') for i in (1,2,3)})
        self.assert_accounted()

    def test_nulls_zero_free_item_and_invalid_fields(self):
        self.parent_chain()
        self.rows('orders',[(2,101,None,None,None,None,TS),(3,None,10,'PAID','USD',TS,TS)])
        self.rows('order_items',[(1,500,100,1,0,TS),(2,501,100,None,-1,TS)])
        self.rows('payments',[(1,700,100,0,TS)])
        self.rows('refunds',[(1,900,None,0,TS)])
        result=self.decisions()
        self.assertEqual(result[('order_items',1)],('ACCEPTED',1))
        for key in [('orders',2),('orders',3),('order_items',2),('payments',1),('refunds',1)]:
            self.assertEqual(result[key],('QUARANTINED',None))
        self.assertEqual(self.findings(), {
            ('orders',2,'INVALID_CUSTOMER_ID'),('orders',2,'INVALID_ORDER_STATUS'),
            ('orders',2,'UNSUPPORTED_CURRENCY'),('orders',2,'MISSING_ORDER_TIMESTAMP'),
            ('orders',3,'INVALID_BUSINESS_ID'),('order_items',2,'INVALID_QUANTITY'),
            ('order_items',2,'INVALID_UNIT_PRICE'),('payments',1,'INVALID_PAYMENT_AMOUNT'),
            ('refunds',1,'INVALID_PAYMENT_ID'),('refunds',1,'INVALID_REFUND_AMOUNT')
        })
        self.assert_accounted()

    def test_empty_input(self):
        self.assertEqual(self.decisions(),{})
        self.assertEqual(self.findings(),set())
        self.assert_accounted()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--engine',choices=('duckdb','sqlite'),default='duckdb')
    args=parser.parse_args()
    ENGINE=args.engine
    unittest.main(argv=[__file__],verbosity=2)
