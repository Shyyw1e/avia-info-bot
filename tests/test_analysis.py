import unittest

try:
    import pandas as pd
    from analysis.analyze import permutation_test, prepare_data
except ImportError:
    pd = None


@unittest.skipIf(pd is None, 'Не установлены зависимости анализа')
class AnalysisTests(unittest.TestCase):
    def test_preparation_drops_missing_duplicates_and_wrong_types(self):
        row = {'id': 1, 'name': 'Airport', 'type': 'medium_airport', 'iso_country': 'RU',
               'scheduled_service': 'yes', 'iso_region': 'RU-MOS',
               'latitude_deg': 55, 'longitude_deg': 37, 'elevation_ft': 100}
        rows = [row, row.copy(), dict(row, id=2, latitude_deg=60, elevation_ft=200),
                dict(row, id=3, latitude_deg=65, elevation_ft=300),
                dict(row, id=4, elevation_ft=None), dict(row, id=5, type='heliport')]
        clean, audit = prepare_data(pd.DataFrame(rows))
        self.assertEqual(len(clean), 3)
        self.assertEqual(audit['duplicate_ids_removed'], 1)
        self.assertEqual(audit['missing_or_invalid_removed'], 1)
        self.assertAlmostEqual(clean.loc[0, 'elevation_m'], 30.48)

    def test_permutation_reproducible_and_pandas_agreement(self):
        x = [1, 2, 3, 4, 5, 6, 7, 8]
        y = [8, 7, 6, 5, 4, 3, 2, 1]
        first = permutation_test(x, y, permutations=999, seed=7)
        self.assertEqual(first, permutation_test(x, y, permutations=999, seed=7))
        self.assertAlmostEqual(first[0], pd.Series(x).corr(pd.Series(y)))
        self.assertLess(first[1], 0.05)

    def test_permutation_bad_data(self):
        for x, y in (([1, 1, 1], [1, 2, 3]), ([1, 2], [2, 3]), ([1, 2, 3], [3, 2])):
            with self.assertRaises(ValueError):
                permutation_test(x, y)


if __name__ == '__main__':
    unittest.main()
