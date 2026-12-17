import argparse
import unittest
from benchmarks.benchmark import dataset, fingerprint, run_case, validate, ROOT

ENGINE="duckdb"

class BenchmarkTests(unittest.TestCase):
    def test_generator_reproducible_and_all_records_accounted(self):
        a=dataset(20,.25,.2,101)
        b=dataset(20,.25,.2,101)
        self.assertEqual(a,b)
        tables,golden,counts,retries=a
        self.assertEqual(sum(counts.values()),5)
        self.assertEqual(retries,3)
        raw=sum(len(rows) for table,rows in tables.items() if table.startswith("raw_"))
        self.assertEqual(raw,len(golden["decisions"]))
        self.assertEqual(len({(r[0],r[1]) for r in golden["decisions"]}),raw)
        self.assertEqual(fingerprint(a),fingerprint(b))
        self.assertNotEqual(fingerprint(a),fingerprint(dataset(20,.25,.2,102)))

    def test_clean_control_and_full_fault_workload(self):
        _,clean,counts,retries=dataset(10,0,.2,42)
        self.assertEqual((counts,retries,clean["summary"][0][-1]),({},2,"READY"))
        _,dirty,counts,retries=dataset(8,1,.2,42)
        self.assertEqual(counts,{"missing_payment":2,"null_price":2,"conflicting_order":2,"over_refund":2})
        self.assertEqual(retries,0)
        self.assertEqual(dirty["summary"][0][-1],"BLOCKED")
        self.assertEqual(dirty["summary"][0][22],18)

    def test_failed_correctness_cannot_pass(self):
        _,expected,_,_=dataset(4,.5,0,12)
        wrong={**expected,"decisions":expected["decisions"][:-1]}
        with self.assertRaises(AssertionError):
            validate(wrong,expected)

    def test_sql_strategies_have_identical_correct_outputs(self):
        opts=(8,.5,.5,42,1,ROOT/"reference_sql")
        a=run_case(ENGINE,"views",*opts)
        b=run_case(ENGINE,"materialized",*opts)
        self.assertEqual(a["input_sha256"],b["input_sha256"])
        self.assertEqual(a["output_sha256"],b["output_sha256"])
        self.assertEqual((a["correctness"],b["correctness"]),("PASS","PASS"))
        self.assertEqual(a["quarantined_records"],9)
        self.assertEqual(a["readiness"],"BLOCKED")

    def test_clean_sql_control(self):
        result=run_case(ENGINE,"materialized",10,0,.2,42,1,ROOT/"reference_sql")
        self.assertEqual((result["readiness"],result["quarantined_records"],result["suppressed_records"]),
                         ("READY",0,2))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",choices=("sqlite","duckdb"),default="duckdb")
    ENGINE=p.parse_args().engine
    unittest.main(argv=[__file__],verbosity=2)
