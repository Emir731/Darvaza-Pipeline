from __future__ import annotations
import unittest
from scripts.merge_change_products import merge_manifests

class MergeChangeProductsTests(unittest.TestCase):
    def manifest(self, rows=None):
        rows = rows or []
        return {"observations":[{"id":str(i)} for i in range(1000)],
                "change_products":list(rows), "before_after_pairs":list(rows)}
    def test_union_and_local_record_wins(self):
        remote=self.manifest([{"id":"same","value":"remote"},{"id":"remote"}])
        local=self.manifest([{"id":"same","value":"local"},{"id":"local"}])
        result=merge_manifests(local,remote,require_pairs=True)
        self.assertEqual({x["id"] for x in result["change_products"]},{"same","remote","local"})
        self.assertEqual(next(x for x in result["change_products"] if x["id"]=="same")["value"],"local")
    def test_empty_pairs_are_rejected(self):
        with self.assertRaisesRegex(ValueError,"comparison products are missing"):
            merge_manifests(self.manifest(),self.manifest(),require_pairs=True)
    def test_truncated_remote_manifest_is_rejected(self):
        local=self.manifest([{"id":"local"}]); remote=self.manifest([{"id":"remote"}])
        remote["observations"]=remote["observations"][:182]
        with self.assertRaisesRegex(ValueError,"Truncated canonical manifest"):
            merge_manifests(local,remote,require_pairs=True)

if __name__ == "__main__":
    unittest.main()
