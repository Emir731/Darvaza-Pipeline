import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from segment_crater_candidates import otsu_threshold,assess_area_sensitivity,is_quality_rejection
from validate_crater_reference import overlap_metrics,boundary_f1,validate_reference_metadata

class SegmentationTests(unittest.TestCase):

    def test_sentinel2_tile_extraction_is_exact(self):
        from crater_temporal_pairs import sentinel2_tile
        self.assertEqual(
            sentinel2_tile("S2A_MSIL2A_20210528T013546_N0300_R063_T40TFK_20210528T013546"),
            "40TFK",
        )
        self.assertEqual(sentinel2_tile("scene_without_mgrs_tile"), "unknown")

    def test_area_sensitivity_is_withheld_for_unstable_candidates(self):
        quality,summary,diagnostics,status=assess_area_sensitivity(100,[400,3550,32400])
        self.assertEqual(quality,"unstable_segmentation_sensitivity_do_not_use_area")
        self.assertIsNone(summary)
        self.assertEqual(status,"not_reported_unstable_segmentation")
        self.assertGreater(diagnostics["max_min_ratio"],2.0)

    def test_area_sensitivity_can_be_reported_as_exploratory_only(self):
        quality,summary,diagnostics,status=assess_area_sensitivity(100,[8000,8500,9000])
        self.assertEqual(quality,"usable_for_exploratory_comparison")
        self.assertIsNotNone(summary)
        self.assertEqual(status,"algorithmic_sensitivity_only_not_confidence_interval")

    def test_low_coverage_withholds_area(self):
        quality,summary,diagnostics,status=assess_area_sensitivity(9,[8000,8500,9000])
        self.assertEqual(quality,"low_valid_pixel_coverage_do_not_use_area")
        self.assertIsNone(summary)
        self.assertEqual(status,"not_reported_low_valid_coverage")

    def test_otsu_separates_two_modes(self):
        values=np.concatenate([np.full(100,-1.0),np.full(100,1.0)])
        threshold=otsu_threshold(values)
        self.assertGreater(threshold,-1.0)
        self.assertLess(threshold,1.0)

    def test_scene_suitability_rejections_are_not_pipeline_faults(self):
        self.assertTrue(is_quality_rejection(RuntimeError(
            "No stable candidate component intersected the 120 m centre seed zone; no area is reported."
        )))
        self.assertTrue(is_quality_rejection(ValueError("Too few valid pixels for Otsu threshold")))
        self.assertFalse(is_quality_rejection(RuntimeError("HTTP 503 from raster asset host")))
        self.assertFalse(is_quality_rejection(ValueError("Missing Sentinel-2 asset B11")))

    def test_perfect_overlap(self):
        mask=np.zeros((20,20),dtype=bool); mask[5:15,5:15]=True
        metrics=overlap_metrics(mask,mask)
        self.assertEqual(metrics["intersection_over_union"],1.0)
        self.assertEqual(metrics["dice"],1.0)
        self.assertEqual(metrics["precision"],1.0)
        self.assertEqual(metrics["recall"],1.0)

    def test_disjoint_overlap(self):
        a=np.zeros((20,20),dtype=bool); b=a.copy()
        a[1:5,1:5]=True; b[10:15,10:15]=True
        self.assertEqual(overlap_metrics(a,b)["intersection_over_union"],0.0)

    def test_boundary_f1_perfect(self):
        mask=np.zeros((30,30),dtype=bool); mask[5:25,5:25]=True
        self.assertEqual(boundary_f1(mask,mask,2)["boundary_f1"],1.0)

    def test_reference_requires_distinct_independent_roles(self):
        meta={"reference_id":"r1","source_url":"https://example.org/ref",
          "image_acquisition_date":"2025-01-01","annotation_date":"2025-01-02",
          "resolution_m":1,"coordinate_reference_system":"EPSG:4326",
          "annotator_id":"A","independent_reviewer_id":"A",
          "annotation_protocol":"protocol","license":"CC-BY",
          "independent_of_model":True,"reference_not_derived_from_candidate":True,
          "reviewer_approved":True,"review_date":"2025-01-03",
          "horizontal_accuracy_m":1.0,"annotation_uncertainty_m":1.0,
          "co_registration_rmse_m":1.0,"uncertainty_model":"independent_1sigma_gaussian"}
        with self.assertRaises(ValueError): validate_reference_metadata(meta)

if __name__=="__main__": unittest.main()
