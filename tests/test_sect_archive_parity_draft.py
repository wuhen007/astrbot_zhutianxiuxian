"""Unrun drafts for source-confirmed Association archive shapes and safe failures."""

import json
from pathlib import Path
import tempfile

from core.legacy_import import preflight


def _write_archive(root: Path, *, nested: bool, relation_key: str = "time",
                   relation_stamp=1_700_000_000_000, garden=True,
                   file_sect_name: str = "青云宗", embedded_sect_name: str = "青云宗",
                   disciples=None):
    data_root = root / "resources" / "data" if nested else root
    player_dir = data_root / "xiuxian_player"
    association_dir = data_root / "association"
    player_dir.mkdir(parents=True)
    association_dir.mkdir(parents=True)

    relation = {"宗门名称": embedded_sect_name, "职位": "宗主",
                relation_key: ["2023-11-14", relation_stamp]}
    player_raw = {"id": "qg_master", "名号": "掌门", "level_id": 22,
                  "宗门": relation}
    player_path = player_dir / "master.json"
    player_path.write_text(json.dumps(player_raw, ensure_ascii=False), encoding="utf-8")

    association = {
        "宗门名称": embedded_sect_name,
        "宗门等级": 1,
        "创立时间": ["2023-11-14", 1_700_000_000_000],
        "灵石池": 0,
        "宗门驻地": 0,
        "宗门建设等级": 0,
        "宗门神兽": 0,
        "宗主": "qg_master",
        "副宗主": [],
        "长老": [],
        "内门弟子": [],
        "外门弟子": [],
        "所有成员": ["qg_master"],
        "维护时间": 1_700_000_000_000,
        "大阵血量": 114_514,
        "最低加入境界": 1,
        "power": 0,
        "宗门弟子": disciples or [],
        "宗门弟子序号": 0,
        "宗门仓库": {"药材": 0, "丹药": 0, "法器": 0},
        "宗门声望": 0,
        "宗门运营": {"上次结算": 1_700_000_000_000, "连续运营": 0},
    }
    if garden:
        association["药园"] = {"药园等级": 1, "作物": []}
    association_path = association_dir / f"{file_sect_name}.json"
    association_path.write_text(json.dumps(association, ensure_ascii=False), encoding="utf-8")
    return data_root, player_path, association_path, player_raw, association


def draft_original_plugin_root_layout_and_time_aliases():
    """AssociationAdmin writes time/ms; old Association.exit explicitly accepts 加入时间."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        data_root, player_file, association_file, player_before, association_before = _write_archive(
            root, nested=True, relation_key="time")
        report = preflight(root)
        assert report["ready"]
        assert report["players"][0]["doc"]["ext"]["sect_joined_at"] == 1_700_000_000_000
        assert report["sects"][0]["created_at"] == 1_700_000_000
        assert any("药园" in warning and "legacy_source" in warning for warning in report["warnings"])
        # The documented config accepts the resources/data directory itself too.
        assert preflight(data_root)["ready"]
        assert json.loads(player_file.read_text(encoding="utf-8")) == player_before
        assert json.loads(association_file.read_text(encoding="utf-8")) == association_before
        assert (data_root / "xiuxian_player").is_dir()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_archive(root, nested=False, relation_key="加入时间")
        report = preflight(root)
        assert report["ready"]
        assert report["players"][0]["doc"]["ext"]["sect_joined_at"] == 1_700_000_000_000


def draft_rejects_unmapped_membership_and_inconsistent_association_identity():
    """Bad relation stamps or ambiguous archive identity never produce a partial mapping."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_archive(root, nested=False, relation_stamp="not-a-timestamp")
        report = preflight(root)
        assert not report["ready"]
        assert any("time/加入时间" in error for error in report["errors"])

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_archive(root, nested=False, file_sect_name="青云宗备份")
        report = preflight(root)
        assert not report["ready"]
        assert any("文件名不一致" in error for error in report["errors"])


def draft_rejects_malformed_disciples_instead_of_fabricating_identity():
    """Original SectDisciples producer writes positive unique IDs and complete recruit fields."""
    bad_disciples = [{
        "id": 0, "名号": "无编号弟子", "灵根": {"name": "木灵根"},
        "天资等级": "超凡资质", "专长": "采药", "灵根契合度": 1,
        "境界": "练气", "培养等级": 0, "忠诚度": 60,
        "状态": "待命", "招募时间": 1_700_000_000_000,
    }]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_archive(root, nested=False, garden=False, disciples=bad_disciples)
        report = preflight(root)
        assert not report["ready"]
        assert any("序号缺失" in error for error in report["errors"])
