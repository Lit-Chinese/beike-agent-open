"""P0：配置和仓库数据（docs/spec/09_单元测试计划.md 4.16）。

- 收紧配置关掉的插件 id 在 dsh 里都存在（拼错了收紧就悄悄失效）；
- 关掉的插件提供的服务，没有别的还开着的插件“必须要”（比如关了插件管理，“更多”菜单还等着它的 pluginNavigation，整页打不开）；
- 书库当前版本和 .gitignore 白名单对得上；.gitignore 不许行尾注释（v1.0.1 的教训）。
"""
from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path

from helpers import ROOT, dsh_repo

LOCKDOWN = ROOT / "config" / "dsh-beike-lockdown.patch.yml"


def lockdown_ids() -> list[str]:
    return re.findall(r"^- id: (\S+)\n\s+disabled: true", LOCKDOWN.read_text(encoding="utf8"), re.M)


def bundle_entries(repo: Path) -> dict[str, str]:
    """dsh 的 base、web-app 两层里登记的插件：id → 包名。"""
    entries = {}
    for name in ("base", "web-app"):
        text = (repo / "packages" / "bundle" / name / "cordis.patch.yml").read_text(encoding="utf8")
        entries.update(dict(re.findall(r"- id: (\S+)\s*\n\s+name: '([^']+)'", text)))
    return entries


def package_dirs(repo: Path) -> dict[str, Path]:
    dirs = {}
    for top, subdirs, files in os.walk(repo / "packages"):
        subdirs[:] = [d for d in subdirs if d not in ("node_modules", "lib", "dist", "tests", "test")]
        if "package.json" in files:
            try:
                dirs[json.loads((Path(top) / "package.json").read_text())["name"]] = Path(top)
            except (KeyError, json.JSONDecodeError):
                pass
    return dirs


def sources(directory: Path):
    for path in (directory / "src").rglob("*.ts*") if (directory / "src").is_dir() else []:
        if ".test." not in path.name and ".spec." not in path.name:
            yield path.read_text(encoding="utf8", errors="ignore")


def provided(directory: Path) -> set[str]:
    return {m for text in sources(directory) for m in re.findall(r"provide\(\s*['\"]([\w.]+)['\"]", text)}


def required(directory: Path) -> set[str]:
    """插件声明“没有就不启动”的服务：export const inject = ['a', 'b', …] 里的字符串。"""
    found = set()
    for text in sources(directory):
        for block in re.findall(r"export const inject\s*=\s*\[([^\]]*)\]", text):
            found |= set(re.findall(r"['\"]([\w.]+)['\"]", block))
    return found


def broken_by(disabled: set[str], repo: Path) -> list[str]:
    """关掉 disabled 以后，还开着的插件里谁缺了必需的服务。"""
    entries, dirs = bundle_entries(repo), package_dirs(repo)
    gone = set()
    for plugin_id in disabled:
        if entries.get(plugin_id) in dirs:
            gone |= provided(dirs[entries[plugin_id]])
    problems = []
    for plugin_id, package in entries.items():
        if plugin_id in disabled or package not in dirs:
            continue
        missing = required(dirs[package]) & gone
        if missing:
            problems.append(f"{plugin_id} 要 {sorted(missing)}")
    return problems


# 开源版不带书库正文，思维链只带骨架（见 README）；要用到它们的用例在数据缺席时跳过。
import pathlib as _pl, unittest as _ut
_DATA = _pl.Path(__file__).resolve().parents[1] / "data"
_FULL = (_DATA / "chain/canonical/nested/G3.json").exists() and (_DATA / "kb/library/current.json").exists()
_need_full = _ut.skipUnless(_FULL, "开源版不带书库和全量思维链")


class LockdownTest(unittest.TestCase):
    def setUp(self):
        self.repo = dsh_repo()
        if not self.repo:
            self.skipTest("没有 dsh（scripts/setup_dsh.sh）")

    def test_ut_cfg_02_every_locked_plugin_id_exists_in_dsh(self):
        ids = lockdown_ids()
        self.assertGreaterEqual(len(ids), 11)
        missing = [i for i in ids if i not in bundle_entries(self.repo)]
        self.assertEqual(missing, [], "收紧配置里有 dsh 不认得的插件 id")

    def test_ut_cfg_03_switched_off_plugins_leave_nobody_waiting(self):
        self.assertEqual(broken_by(set(lockdown_ids()), self.repo), [])

    def test_ut_cfg_03_the_check_would_have_caught_the_11_02_incident(self):
        """自检：只关插件管理、不关“更多”菜单，检查要能报出来。"""
        without = set(lockdown_ids()) - {"entry-customization"}
        problems = broken_by(without, self.repo)
        self.assertTrue(any(p.startswith("entry-customization") and "pluginNavigation" in p for p in problems), problems)


class RepoDataTest(unittest.TestCase):
    def setUp(self):
        self.ignore = (ROOT / ".gitignore").read_text(encoding="utf8").splitlines()

    @_need_full
    def test_ut_data_02_current_kb_versions_are_the_whitelisted_ones(self):
        library = json.loads((ROOT / "data" / "kb" / "library" / "current.json").read_text())["version"]
        release = json.loads((ROOT / "data" / "kb" / "current.json").read_text())["release_id"]
        self.assertIn(f"!/data/kb/library/{library}/", self.ignore, "当前书库版本要在 .gitignore 白名单里")
        self.assertIn(f"!/data/kb/releases/{release}/", self.ignore, "当前证据发布版本要在 .gitignore 白名单里")
        self.assertTrue((ROOT / "data" / "kb" / "library" / library / "library.sqlite3").is_file())
        self.assertTrue((ROOT / "data" / "kb" / "releases" / release / "manifest.json").is_file())
        whitelisted = [line for line in self.ignore if line.startswith(("!/data/kb/library/2", "!/data/kb/releases/"))]
        self.assertEqual(len(whitelisted), 2, "书库和证据发布都只收当前一版")

    def test_ut_data_05_gitignore_has_no_trailing_comments(self):
        bad = [line for line in self.ignore if line.strip() and not line.lstrip().startswith("#") and " #" in line]
        self.assertEqual(bad, [], "git 不认行尾注释，这样写规则会失效")


if __name__ == "__main__":
    unittest.main()
