import json
import tempfile
import unittest
from pathlib import Path
from daily_pipeline import validate

class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data/ths/history").mkdir(parents=True)
        self.target = "2026-12-02"
        c = [{"code": "00762", "rank": 1, "screen_eligible": True, "latest_date": self.target}]
        self.l = {"meta": {"target_session_hkt": self.target, "total":143,"fresh_count":143,"stale_count":0,"missing_count":0,"history_gap_stocks":0,"history_gap_count":0,"candidate_count":1},
                  "stocks":[{"code":str(i).zfill(5),"latest_date":self.target,"data_status":"fresh"} for i in range(1,144)],
                  "ranked_candidates":c,"double_low_candidates":c,"current_year_only_candidates":[],"previous_year_only_candidates":[]}
        self.s = {"meta":{"target_session":self.target,"candidate_count":1,"analyzed_count":1,"insufficient_count":0},
                  "candidates":[{"code":"00762","rank":1,"signals":{"two_b":False,"retest":False}}]}
        self.r = {"meta":{"target_session":self.target,"signal_candidates":0,"evaluated_count":0,"invalid_count":0},"assessments":[]}
        xml = '<hevo><Block id="35" name="港股低价自选"><security market="UHKM" code="HK0762"/></Block></hevo>'
        for p in ["data/ths/blockstockV3.xml","data/ths/history/"+self.target+"_blockstockV3.xml"]:
            (self.root/p).write_text(xml)
        (self.root/"data/market_calendar.csv").write_text(
            "date,status\\n2026-12-01,MARKET_CLOSED\\n2026-12-02,TRADING_SESSION\\n",
            encoding="utf-8"
        )
        status_lines = ["date,code,name,status,reason"]
        status_lines.extend(
            f"{self.target},{stock['code']},测试股票,NORMAL,OHLCV record exists"
            for stock in self.l["stocks"]
        )
        (self.root/"data/stock_session_status.csv").write_text(
            "\\n".join(status_lines) + "\\n", encoding="utf-8"
        )
    def tearDown(self):
        self.tmp.cleanup()
    def save(self):
        for n,d in [("latest",self.l),("entry_signals",self.s),("risk_manager",self.r)]:
            (self.root/"data"/(n+".json")).write_text(json.dumps(d))
    def test_valid(self):
        self.save()
        validate(self.root,self.target)
    def test_stale_date(self):
        self.save()
        with self.assertRaises(ValueError):
            validate(self.root,"2026-12-03")
    def test_missing_stock(self):
        self.l["stocks"].pop()
        self.save()
        with self.assertRaises(ValueError):
            validate(self.root,self.target)
    def test_signal_rank(self):
        self.s["candidates"][0]["rank"]=2
        self.save()
        with self.assertRaises(ValueError):
            validate(self.root,self.target)
    def test_risk_subset(self):
        self.s["candidates"][0]["signals"]["retest"]=True
        self.save()
        with self.assertRaises(ValueError):
            validate(self.root,self.target)
    def test_xml_mismatch(self):
        self.save()
        (self.root/"data/ths/blockstockV3.xml").write_text("<hevo/>")
        with self.assertRaises(ValueError):
            validate(self.root,self.target)

if __name__ == "__main__":
    unittest.main()
