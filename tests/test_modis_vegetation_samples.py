import unittest
from scripts.build_modis_vegetation_samples import has_sufficient_valid_years, modis_quality_is_acceptable, select_annual_dates, summarize_subset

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
    def test_requires_eight_quality_approved_years_per_city(self):
        self.assertTrue(has_sufficient_valid_years([{"valid_pixel_count": 1}] * 8))
        self.assertFalse(has_sufficient_valid_years([{"valid_pixel_count": 1}] * 7))
        self.assertFalse(has_sufficient_valid_years([{"valid_pixel_count": 0}] * 10))

    def test_decodes_modland_and_vi_usefulness_bit_fields(self):
        self.assertTrue(modis_quality_is_acceptable(0))
        self.assertTrue(modis_quality_is_acceptable(4))
        self.assertFalse(modis_quality_is_acceptable(1))
        self.assertFalse(modis_quality_is_acceptable(2))
        self.assertFalse(modis_quality_is_acceptable(8))
        self.assertFalse(modis_quality_is_acceptable(65535))

    def test_uses_good_qa_bits_and_applies_ndvi_scale(self):
        payload={"subset":[
          {"band":"250m_16_days_NDVI","data":[5000,6000,-3000,9000,10000]},
          {"band":"250m_16_days_VI_Quality","data":[0,4,0,1,8]}]}
        result=summarize_subset(payload)
        self.assertEqual(result["valid_pixel_count"],2)
        self.assertEqual(result["good_qa_pixel_count"],3)
        self.assertEqual(result["mean_ndvi"],0.55)
        self.assertEqual(result["median_ndvi"],0.55)
    def test_missing_or_misaligned_qa_fails_closed(self):
        with self.assertRaisesRegex(ValueError,"bands are missing"):
            summarize_subset({"subset":[{"band":"250m_16_days_NDVI","data":[5000]}]})
        with self.assertRaisesRegex(ValueError,"different lengths"):
            summarize_subset({"subset":[
              {"band":"250m_16_days_NDVI","data":[5000,6000]},
              {"band":"250m_16_days_VI_Quality","data":[0]}]})

if __name__=="__main__": unittest.main()
