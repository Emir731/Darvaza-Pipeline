import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from segment_crater_candidates import otsu_threshold
from validate_crater_reference import overlap_metrics,boundary_f1,validate_reference_metadata

class SegmentationTests(unittest.TestCase):
    def test_otsu_separates_two_modes(self):
        values=np.concatenate([np.full(100,-1.0),np.full(100,1.0)])
        threshold=otsu_threshold(values)
        self.assertGreater(threshold,-1.0)
        self.assertLess(threshold,1.0)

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
          "independent_of_model":True,"reference_not_derived_from_candidate":True}
        with self.assertRaises(ValueError): validate_reference_metadata(meta)

if __name__=="__main__": unittest.main()
