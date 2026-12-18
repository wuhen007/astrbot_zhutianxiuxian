"""AST-isolated PlayerControl.player_efficiency handler contract tests.

These exercise the extracted handler against a fake host; they are not a live
AstrBot entrypoint or platform-flow test.
"""

import ast
import asyncio
from pathlib import Path
import types
import unittest

from core import (cultivate, daotreasure, gongfa_teaching, linggen, mingge, motou,
                  pet, plane, puppet, sect_deep, xtzb)
from core.player import PlayerDoc


def extract_helper(name="_cultivation_exp_per_min"):
    source = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.AsyncFunctionDef)
                  and node.name == name)
    method.decorator_list = []
    module = ast.Module(body=[ast.ImportFrom(
        module="__future__", names=[ast.alias(name="annotations")], level=0), method], type_ignores=[])
    env = {"linggen": linggen, "mingge": mingge, "motou": motou, "pet": pet,
           "pup_mod": puppet, "dt_mod": daotreasure, "gft_mod": gongfa_teaching,
           "sec_mod": sect_deep, "xt_mod": xtzb, "plane": plane,
           "cultivate": cultivate,
           "time": types.SimpleNamespace(time=lambda: 1000)}
    exec(compile(ast.fix_missing_locations(module), "main.py:cultivation-rate", "exec"), env)
    return env[name]


class CultivationEfficiencyHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_root_pet_sect_blessing_and_crack_multipliers_are_in_rate(self):
        method = extract_helper()

        async def get_sect(name):
            return {"level": 2}

        async def get_calamity():
            return {"sect_deep": {"s": {"place": "洞天"}}}

        host = types.SimpleNamespace(
            item_index={"功法": {"修炼加成": 0.2}},
            db=types.SimpleNamespace(get_sect=get_sect, get_calamity=get_calamity),
            _val=lambda key, default: default,
            _sec_rows=lambda: [{"name": "洞天", "efficiency": 0.5}],
        )
        doc = PlayerDoc(uid="rate", realm_index=0, ext={
            "linggen": {"eff": 0.2}, "gongfa": ["功法"], "sect": "s",
            "pet": {"type": "修炼", "加成": 0.1},
            "evil": {"crack_until": 1060},
        })
        # (1 + root .2 + skill .2 + pet .1 + sect level .1 + cave .5) × crack .9
        self.assertEqual(await method(host, doc, 1000), 18)

    async def test_status_preview_calls_same_settlement_formula(self):
        method = extract_helper("_cultivation_preview")
        doc = PlayerDoc(uid="preview", state="闭关中", state_start=100,
                        exp=40, ext={"xueqi": 7})
        world = {"decree": None}
        host = types.SimpleNamespace(
            _cultivation_exp_per_min=lambda _doc, _now: asyncio.sleep(0, result=20),
            db=types.SimpleNamespace(
                get_calamity=lambda: asyncio.sleep(0, result={}),
                get_inventory=lambda _uid: asyncio.sleep(0, result={})),
            _sect_kongtong_multiplier=lambda _doc, _world: asyncio.sleep(0, result=1),
        )
        result, deltas = await method(host, doc, 3700, 60)
        self.assertIn("修为 +1,200", result)
        self.assertEqual(deltas, {})
        self.assertEqual((doc.exp, doc.ext["xueqi"]), (40, 7))


if __name__ == "__main__":
    unittest.main()
