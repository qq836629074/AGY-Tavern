"""Unit tests for player-customizable asset grouping & persistence."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.asset_groups import load_asset_groups, mutate_asset_groups, save_asset_groups
from core.updater import PROTECTED_EXACT_FILES


class TestAssetGroups(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "data").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_protected_file_registered(self) -> None:
        self.assertIn("data/asset_groups.json", PROTECTED_EXACT_FILES)

    def test_load_missing_and_corrupted(self) -> None:
        self.assertEqual(load_asset_groups(self.root), {"version": 1, "views": {}})
        bad = self.root / "data" / "asset_groups.json"
        bad.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(load_asset_groups(self.root), {"version": 1, "views": {}})

    def test_full_crud_lifecycle(self) -> None:
        # Create
        res1 = mutate_asset_groups(
            self.root,
            "create_group",
            {"view_id": "scenarios", "label": "最爱常玩", "icon": "⭐"},
        )
        self.assertTrue(res1["ok"])
        gid1 = res1["group"]["id"]
        self.assertTrue(gid1.startswith("cg_"))

        # Duplicate label rejected
        with self.assertRaises(ValueError):
            mutate_asset_groups(
                self.root,
                "create_group",
                {"view_id": "scenarios", "label": "最爱常玩", "icon": "🔥"},
            )

        # Create second with initial items
        res2 = mutate_asset_groups(
            self.root,
            "create_group",
            {
                "view_id": "scenarios",
                "label": "二创自设",
                "icon": "🧩",
                "item_ids": ["sc_a", "sc_b"],
            },
        )
        gid2 = res2["group"]["id"]

        # Rename
        res_ren = mutate_asset_groups(
            self.root,
            "rename_group",
            {"view_id": "scenarios", "group_id": gid1, "label": "精选收藏", "icon": "💖"},
        )
        self.assertEqual(res_ren["group"]["label"], "精选收藏")
        self.assertEqual(res_ren["group"]["icon"], "💖")

        # Reorder
        mutate_asset_groups(
            self.root,
            "reorder_groups",
            {"view_id": "scenarios", "group_ids": [gid2, gid1]},
        )
        loaded = load_asset_groups(self.root)
        self.assertEqual([g["id"] for g in loaded["views"]["scenarios"]["groups"]], [gid2, gid1])

        # Assign batch + unassign single
        mutate_asset_groups(
            self.root,
            "assign_items",
            {"view_id": "scenarios", "item_ids": ["sc_a", "sc_c"], "group_id": gid1},
        )
        mutate_asset_groups(
            self.root,
            "assign_items",
            {"view_id": "scenarios", "item_id": "sc_b", "group_id": ""},
        )
        assigns = load_asset_groups(self.root)["views"]["scenarios"]["assignments"]
        self.assertEqual(assigns, {"sc_a": gid1, "sc_c": gid1})

        # Delete group cleans dangling assignments
        mutate_asset_groups(
            self.root,
            "delete_group",
            {"view_id": "scenarios", "group_id": gid1},
        )
        loaded_after = load_asset_groups(self.root)
        self.assertEqual([g["id"] for g in loaded_after["views"]["scenarios"]["groups"]], [gid2])
        self.assertEqual(loaded_after["views"]["scenarios"]["assignments"], {})

        # Reset view
        mutate_asset_groups(self.root, "reset_view", {"view_id": "scenarios"})
        self.assertEqual(load_asset_groups(self.root)["views"], {})

    def test_invalid_view_id_and_utf8_bom(self) -> None:
        with self.assertRaises(ValueError):
            mutate_asset_groups(
                self.root,
                "create_group",
                {"view_id": "../bad", "label": "x"},
            )
        p = self.root / "data" / "asset_groups.json"
        raw = {
            "version": 1,
            "views": {
                "novels": {
                    "groups": [{"id": "cg_12345678", "label": "追更", "icon": "🔥", "order": 0}],
                    "assignments": {"online:abc": "cg_12345678", "stale": "cg_missing"},
                }
            },
        }
        p.write_text("\ufeff" + json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        loaded = load_asset_groups(self.root)
        self.assertEqual(loaded["views"]["novels"]["assignments"], {"online:abc": "cg_12345678"})


if __name__ == "__main__":
    unittest.main()
