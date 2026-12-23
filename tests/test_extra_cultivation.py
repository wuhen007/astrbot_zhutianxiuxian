import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.player import PlayerDoc
from core import extra_cultivation as extra


class ExtraCultivationState(unittest.TestCase):
    def test_imported_track_ids_are_preserved_independently(self):
        doc = PlayerDoc(uid='legacy', realm_index=40, physique_index=35, ext={
            'legacy_source': {
                'mijinglevel_id': 16,
                'xiangulevel_id': 15,
                'huafenlevel_id': 13,
            },
        })
        self.assertEqual(extra.levels_of(doc), {'mijing': 16, 'xiangu': 15, 'huafen': 13})

    def test_python_projection_advances_when_its_source_track_advances(self):
        doc = PlayerDoc(uid='native', realm_index=2)
        before = extra.level_of(doc, 'mijing')
        doc.realm_index += 2
        self.assertEqual(extra.level_of(doc, 'mijing'), before + 1)

    def test_beginning_a_route_uses_its_source_entry_level_not_main_projection(self):
        doc = PlayerDoc(uid='high-main-new-route', realm_index=50)

        entered, _message, level = extra.begin_track(doc, 'mijing')

        self.assertTrue(entered)
        self.assertEqual(level, extra.INITIAL_TRACK_LEVELS['mijing'])
        self.assertEqual(extra.level_of(doc, 'mijing'), extra.INITIAL_TRACK_LEVELS['mijing'])

    def test_selected_route_keeps_its_own_level_after_main_realm_growth(self):
        doc = PlayerDoc(uid='selected-route-does-not-project', realm_index=10)
        extra.begin_track(doc, 'mijing')
        extra.set_level(doc, 'mijing', 5)
        doc.realm_index = 50

        self.assertEqual(extra.level_of(doc, 'mijing'), 5)

    def test_shared_authority_uses_selected_route_not_unselected_projection(self):
        doc = PlayerDoc(uid='selected-route-shared-authority', realm_index=50)
        extra.begin_track(doc, 'mijing')

        self.assertEqual(extra.realm_authority_level(doc), 1)

        extra.set_level(doc, 'mijing', 7)
        self.assertEqual(extra.realm_authority_level(doc), 7)

    def test_legacy_route_level_survives_one_time_state_migration(self):
        doc = PlayerDoc(uid='legacy-route', realm_index=12, ext={
            'extra_cultivation': {
                'version': 1,
                'levels': {'mijing': 7, 'xiangu': 1, 'huafen': 1},
                'synced': {'mijing': 5, 'xiangu': 1, 'huafen': 1},
                'overrides': {'mijing': True, 'xiangu': False, 'huafen': False},
            },
        })

        self.assertEqual(extra.level_of(doc, 'mijing'), 8)
        extra.set_level(doc, 'mijing', 6)
        self.assertEqual(extra.level_of(doc, 'mijing'), 6)

    def test_reforge_reduces_only_extra_tracks_and_clears_route_extremes(self):
        doc = PlayerDoc(uid='legacy', realm_index=40, physique_index=35, ext={
            'legacy_source': {
                'mijinglevel_id': 16,
                'xiangulevel_id': 9,
                'huafenlevel_id': 13,
            },
            'flower': {'level': 13, 'extremes': ['本源觉醒'], 'accum': 100},
            'xiangu': {
                'shenhuo': {'已点燃': True, '极境达成': True, '极境名称': '神火极境'},
                'xianqi': 2,
                'xianqi_detail': ['第一道仙气'],
            },
        })
        result = extra.reforge(doc)
        self.assertEqual(result['next'], {'mijing': 15, 'xiangu': 8, 'huafen': 12})
        self.assertEqual(doc.realm_index, 40)
        self.assertEqual(doc.physique_index, 35)
        self.assertEqual(doc.ext['flower']['level'], 12)
        self.assertEqual(doc.ext['flower']['extremes'], [])
        self.assertEqual(doc.ext['xiangu']['xianqi'], 0)
        self.assertFalse(doc.ext['xiangu']['shenhuo']['极境达成'])

    def test_initial_tracks_cannot_be_reduced(self):
        doc = PlayerDoc(uid='new')
        self.assertFalse(extra.reforge(doc)['changed'])


if __name__ == '__main__':
    unittest.main()
