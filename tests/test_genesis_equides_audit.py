import unittest
from scripts.genesis_equides_audit import resolve, index_inventory, pedigree_inventory, DEPTH, make_sample

D = {"name": "ÉTOILE BLEUE", "sire": "PÈRE", "dam": "MÈRE", "birth_year": 2019}
F = {"id": "a" * 22, "nom": "ETOILE BLEUE", "annee_naissance": 2019,
     "pere": {"nom": "PERE"}, "mere": {"nom": "MERE"}}

class TestAudit(unittest.TestCase):
    def test_confirm(self):
        self.assertEqual(resolve(D, {"donnees": [F], "total": 1}), ("matched", F))

    def test_wrong_parent(self):
        self.assertEqual(resolve(D, {"donnees": [dict(F, mere={"nom": "OTHER"})], "total": 1})[0],
                         "parent_or_year_conflict")

    def test_wrong_year(self):
        self.assertEqual(resolve(D, {"donnees": [dict(F, annee_naissance=2020)], "total": 1})[0],
                         "parent_or_year_conflict")

    def test_ambiguous(self):
        self.assertEqual(resolve(D, {"donnees": [F, dict(F, id="b"*22)], "total": 2})[0], "ambiguous")

    def test_truncated(self):
        self.assertEqual(resolve(D, {"donnees": [F], "total": 101})[0], "truncated_candidates")

    def test_missing_source(self):
        self.assertEqual(resolve(dict(D, dam=None), {})[0], "insufficient_source_identity")

    def test_indices_quarantined(self):
        out = index_inventory({"performances": [{"indices": [{"code": "BTR", "annee": 2024, "valeur": "123"}]}]})
        self.assertFalse(out[0]["publication_date_verified"])
        self.assertNotIn("valeur", out[0])

    def test_pedigree(self):
        a = {"id": "x", "generation": 2}
        tree = {"arbre": {"id": F["id"], "generation": 0,
                          "pere": {"id": "p", "generation": 1, "mere": a},
                          "mere": {"id": "m", "generation": 1, "pere": a}},
                "generations": DEPTH, "noeuds": 5, "noeuds_theoriques": 63}
        result = pedigree_inventory(tree, F["id"])
        self.assertEqual(result["known_slots"], 4)
        self.assertEqual(result["repeated_ancestor_ids"], 1)
        tree["arbre"]["pere"]["id"] = F["id"]
        with self.assertRaises(ValueError):
            pedigree_inventory(tree, F["id"])

    def test_sampling_no_performance_selection(self):
        ps = [{"nom": "A", "nomPere": "P", "nomMere": "M", "age": 5, "statut": "PARTANT",
               "ordreArrivee": 1},
              {"nom": "B", "nomPere": "P", "nomMere": "M", "age": 5, "statut": "PARTANT",
               "ordreArrivee": 8}]
        r = {"date": "2026-01-05", "race_id": "2026-01-05_R1C1", "participants": ps}
        a, n = make_sample([r])
        ps[0]["ordreArrivee"] = 8
        self.assertEqual(make_sample([r]), (a,n))
        self.assertEqual(n, 2)

if __name__ == "__main__":
    unittest.main()
