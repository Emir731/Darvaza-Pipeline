import unittest
from scripts.build_modis_vegetation_samples import select_annual_dates, summarize_subset

class ModisVegetationSampleTests(unittest.TestCase):
    def test_selects_nearest_mid_july_composite_per_year(self):
        dates=[
          {"modis_date":"A2016193","calendar_date":"2016-07-11"},
          {"modis_date":"A2016209","calendar_date":"2016-07-27"},
          {"modis_date":"A2017196","calendar_date":"2017-07-15"},
          {"modis_date":"A2018180","calendar_date":"2018-06-29"},
          {"modis_date":"A2018228","calendar_date":"2018-08-16"}]
        result=select_annual_dates(dates,2016,2018)
        self.assertEqual([x["modis_date"] for x in result],["A2016193","A2017196","A2018180"])
        self.assertEqual(len({x["year"] for x in result}),3)
    def test_rejects_dates_outside_matching_window(self):
        self.assertEqual(select_annual_dates([{"modis_date":"A2020001","calendar_date":"2020-01-01"}],2020,2020),[])
    def test_uses_only_strict_good_quality_pixels_and_applies_scale(self):
        payload={"subset":[
          {"band":"250m_16_days_NDVI","data":[5000,6000,-3000,9000,10000]},
          {"band":"250m_16_days_VI_Quality","data":[0,0,0,1,0]}]}
        result=summarize_subset(payload)
        self.assertEqual(result["valid_pixel_count"],3)
        self.assertEqual(result["mean_ndvi"],0.7)
        self.assertEqual(result["median_ndvi"],0.6)
    def test_missing_or_misaligned_qa_fails_closed(self):
        with self.assertRaisesRegex(ValueError,"bands are missing"):
            summarize_subset({"subset":[{"band":"250m_16_days_NDVI","data":[5000]}]})
        with self.assertRaisesRegex(ValueError,"different lengths"):
            summarize_subset({"subset":[
              {"band":"250m_16_days_NDVI","data":[5000,6000]},
              {"band":"250m_16_days_VI_Quality","data":[0]}]})

if __name__=="__main__": unittest.main()
