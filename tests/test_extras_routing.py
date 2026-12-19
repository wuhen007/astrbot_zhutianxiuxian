"""EXTRA_ALIASES 命令路由：必须挂在分发器 handle_extras 上。

原实现把 @filter.command(CMD_EXTRA_MAIN, alias=EXTRA_ALIASES) 错挂在
_handle_xianfu_expedition(self, event, doc, arg) 上：框架会把首段参数当 doc 注入，
而真正的分发器 handle_extras 既无装饰器也无调用点，导致 #基础帮助 / 图鉴 / #练气境界
等 41 个别名全部失效。
"""
import ast
import unittest
from pathlib import Path

from source_analysis import main_ast, main_source

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"
EXTRAS_PATH = Path(__file__).resolve().parents[1] / "core" / "extras.py"


def _tree():
    return main_source(), main_ast()


def _func(tree, name):
    return next(node for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == name)


def _command_decorators(node):
    out = []
    for decorator in node.decorator_list:
        if (isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr == "command"):
            out.append(decorator)
    return out


def _aliases(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == "EXTRA_ALIASES" for t in node.targets):
            return {e.value for e in node.value.elts}
    raise AssertionError("main.py 未找到 EXTRA_ALIASES")


def _handled_commands(path):
    handled = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Compare):
            for comp in node.comparators:
                elts = comp.elts if isinstance(comp, (ast.Tuple, ast.List, ast.Set)) else [comp]
                handled.update(e.value for e in elts
                               if isinstance(e, ast.Constant) and isinstance(e.value, str)
                               and e.value.startswith("#"))
        if isinstance(node, ast.Dict):
            handled.update(k.value for k in node.keys
                           if isinstance(k, ast.Constant) and isinstance(k.value, str)
                           and k.value.startswith("#"))
    return handled


class ExtrasRoutingTests(unittest.TestCase):
    def test_handle_extras_owns_the_command(self):
        _source, tree = _tree()
        handler = _func(tree, "handle_extras")
        decorators = _command_decorators(handler)
        self.assertEqual(len(decorators), 1, "handle_extras 应有且仅有一个 filter.command")
        args = [ast.unparse(a) for a in decorators[0].args]
        keywords = {k.arg: ast.unparse(k.value) for k in decorators[0].keywords}
        self.assertEqual(args, ["CMD_EXTRA_MAIN"])
        self.assertEqual(keywords.get("alias"), "EXTRA_ALIASES")

    def test_handle_extras_takes_no_doc_parameter(self):
        _source, tree = _tree()
        handler = _func(tree, "handle_extras")
        self.assertEqual([a.arg for a in handler.args.args], ["self", "event", "arg"])

    def test_expedition_helper_is_not_a_command(self):
        _source, tree = _tree()
        helper = _func(tree, "_handle_xianfu_expedition")
        self.assertEqual(_command_decorators(helper), [],
                         "仙府历练是内部委派方法，不应再注册为命令")

    def test_handle_extras_delegates_xianfu(self):
        source, tree = _tree()
        body = ast.get_source_segment(source, _func(tree, "handle_extras"))
        self.assertIn('"#探索仙府"', body)
        self.assertIn("self._handle_xianfu_expedition(event, doc, arg)", body)

    def test_every_alias_is_dispatchable(self):
        _source, tree = _tree()
        aliases = _aliases(tree)
        self.assertTrue(aliases)
        missing = sorted(aliases - _handled_commands(EXTRAS_PATH))
        self.assertEqual(missing, [], f"extras.py 未覆盖的别名：{missing}")

    def test_update_notes_is_not_registered_on_both_handlers(self):
        _source, tree = _tree()
        self.assertNotIn("#更新内容", _aliases(tree))
        handler = _func(tree, "handle_update_notes")
        decorators = _command_decorators(handler)
        self.assertEqual(len(decorators), 1)
        self.assertEqual(ast.unparse(decorators[0].args[0]), "CMD_UPDATE_NOTES")
        update_command = next(
            node.value.value for node in tree.body
            if isinstance(node, ast.Assign)
            and any(getattr(target, "id", None) == "CMD_UPDATE_NOTES"
                    for target in node.targets)
            and isinstance(node.value, ast.Constant)
        )
        self.assertEqual(update_command, "#更新内容")


if __name__ == "__main__":
    unittest.main()
