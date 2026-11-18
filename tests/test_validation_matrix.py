import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from build_validation_matrix import build

class ValidationMatrixTests(unittest.TestCase):
    def test_all_scientific_products_remain_independent_pending(self):
        manifest={"observations":[],"change_products":[],"time_series":{}}
        report=build(manifest)
        self.assertEqual(len(report["products"]),6)
        self.assertFalse(report["automated_qa_is_independent_validation"])
        self.assertTrue(all(not p["independent_validation_complete"] for p in report["products"]))
        self.assertEqual(report["overall_status"],"independent_validation_pending")

    def test_crater_reference_result_updates_only_crater_products(self):
        manifest={"observations":[],"change_products":[],"time_series":{"crater_segmentation":{
          "candidate_scenes":[],"validated_boundary_available":False,
          "independent_validation":{"reference_validation_performed":True,"summary":{"criteria_met":True}}}}}
        report=build(manifest)
        boundary=next(x for x in report["products"] if x["id"]=="crater_boundary")
        area=next(x for x in report["products"] if x["id"]=="crater_area")
        rtc=next(x for x in report["products"] if x["id"]=="sentinel1_rtc")
        self.assertTrue(boundary["independent_validation_complete"])
        self.assertTrue(area["independent_validation_complete"])
        self.assertFalse(rtc["independent_validation_complete"])

    def test_processed_rasters_do_not_equal_independent_validation(self):
        manifest={"observations":[{"source_id":"sentinel-1-rtc","processed_at":"2026-01-01T00:00:00Z","assets":[{"role":"cog"}]}],
          "change_products":[],"time_series":{}}
        report=build(manifest)
        item=next(x for x in report["products"] if x["id"]=="sentinel1_rtc")
        self.assertEqual(item["automated_qa_status"],"pipeline_products_available")
        self.assertFalse(item["independent_validation_complete"])

if __name__=="__main__": unittest.main()
