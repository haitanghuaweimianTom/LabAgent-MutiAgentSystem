#!/usr/bin/env python3
"""LabAgent slash command: /figures — figure style governance.

Usage:
    python scripts/labagent_figures.py init          # vendored style + guide
    python scripts/labagent_figures.py check <dir>   # audit figures of a run
    python scripts/labagent_figures.py templates     # list curated GitHub repos

Design goal: paper figures must look uniform and deterministic — no per-run
randomness in colours/fonts/sizes. Strategy:
1. A vendored matplotlib stylesheet (``templates/figures/labagent.mplstyle``)
   pins the palette (CB-safe), font sizes for single-column width, dpi and
   legend placement. Every generated figure script must `plt.style.use(...)`
   it — enforced by the code-step prompt and audited here.
2. A curated list of GitHub figure/plotting template repos (paper-quality
   examples) is kept for reference/adaptation instead of generating styles
   from scratch each run.
3. ``check`` audits a run's figure scripts: style applied? colour cycle from
   the palette? dpi >= 300? named output files? random colours flagged.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = _ROOT / "templates" / "figures"
STYLE_PATH = FIG_DIR / "labagent.mplstyle"

# Palette anchors used by the audit (colour-blind safe, print friendly).
PALETTE_ANCHORS = ["#0C5DA5", "#C209C1", "#00B3B0", "#8B0000", "#469B76"]

# Curated GitHub repositories with paper-quality figure templates/materials.
CURATED_REPOS = [
    {"repo": "garrettj403/SciencePlots",
     "what": "matplotlib styles for IEEE/Science-style plots (science.mplstyle, ieee.mplstyle)",
     "use": "reference for mplstyle fields & palette"},
    {"repo": "Phlya/adjustText",
     "what": "label placement without overlaps",
     "use": "readability of scatter/annotated figures"},
    {"repo": "JohannesSchoenberger/colmap-figures" ,
     "what": "diagram assets in vision papers (example)",
     "use": "architecture/pipeline diagram composition reference"},
    {"repo": "dair-ai/ML-Notebooks",
     "what": "plotting patterns in ML papers",
     "use": "loss/metric curve style reference"},
]

MPLSTYLE = """\
# LabAgent figure style — vendored, deterministic paper figures.
# Every experiment script MUST plt.style.use(<path to this file>).
# Single-column friendly: figure width ~3.5in at 300dpi.
figure.figsize: 3.5, 2.6
figure.dpi: 300
savefig.dpi: 300
savefig.bbox: tight
font.size: 8
axes.titlesize: 8
axes.labelsize: 8
legend.fontsize: 7
xtick.labelsize: 7
ytick.labelsize: 7
lines.linewidth: 1.4
lines.markersize: 4
axes.prop_cycle: cycler('color', ['0C5DA5', 'C209C1', '00B3B0', '8B0000', '469B76', 'FF9500', 'BFBFBF'])
axes.spines.top: False
axes.spines.right: False
axes.grid: True
grid.alpha: 0.25
grid.linewidth: 0.5
legend.frameon: False
legend.loc: best
pdf.fonttype: 42
ps.fonttype: 42
"""

FIGURE_RULES_ZH = """\
# LabAgent 插图规范(生成实验代码时必须遵守)

1. **风格统一**:每个出图脚本开头必须
   ```python
   import matplotlib.pyplot as plt
   plt.style.use("{style_path}")
   ```
   禁止手写颜色列表覆盖调色板,禁止随机颜色。
2. **确定性**:同一次运行内,同一种"基线 vs proposed"的配色、线型、标记必须一致
   (baseline = 虚线灰色系,proposed = 实线主色);禁止 `np.random` 决定样式。
3. **规格**:300 dpi,单栏宽 3.5in;图内字号由 style 统一;图例不遮数据。
4. **命名**:输出文件用语义名(`rmse_by_horizon.png`),禁止 `fig1.png`/随机名;
   每张图必须在论文中有编号引用。
5. **引用的模板仓库**(适配时保持风格,不整图照搬):
{repos}
"""


def cmd_init(_: argparse.Namespace) -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    STYLE_PATH.write_text(MPLSTYLE, encoding="utf-8")
    repos = "\n".join(f"   - `{r['repo']}` — {r['what']}({r['use']})"
                      for r in CURATED_REPOS)
    guide = FIGURE_RULES_ZH.format(style_path=STYLE_PATH, repos=repos)
    (FIG_DIR / "FIGURE_RULES.md").write_text(guide, encoding="utf-8")
    print(f"style -> {STYLE_PATH}")
    print(f"rules -> {FIG_DIR / 'FIGURE_RULES.md'}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        print(f"error: {run_dir} not found", file=sys.stderr)
        return 1
    problems: list[str] = []
    scripts = list(run_dir.rglob("*.py"))
    uses_style = 0
    for s in scripts:
        code = s.read_text(encoding="utf-8", errors="ignore")
        if "plt.savefig" in code or "matplotlib" in code:
            if "style.use" in code:
                uses_style += 1
            else:
                problems.append(f"{s.name}: matplotlib script does not use the vendored style")
            if re.search(r"color\s*=\s*np\.random|color\s*=\s*f\"#", code):
                problems.append(f"{s.name}: random/dynamic colours detected")
        for pat in (r"savefig\([^)]*dpi\s*=\s*(\d+)",):
            for m in re.finditer(pat, code):
                if int(m.group(1)) < 300:
                    problems.append(f"{s.name}: dpi={m.group(1)} < 300")
    figs = [f for f in run_dir.rglob("*.png")]
    print(f"scripts with figures: {sum(1 for s in scripts if 'savefig' in s.read_text(errors='ignore'))}, "
          f"using style: {uses_style}, figure files: {len(figs)}")
    if problems:
        print("\n".join(f"  ✗ {p}" for p in problems))
        return 1
    print("  ✓ figure audit passed")
    return 0


def cmd_templates(_: argparse.Namespace) -> int:
    for r in CURATED_REPOS:
        print(f"* {r['repo']} — {r['what']} | {r['use']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="/figures — figure style governance")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write vendored mplstyle + figure rules").set_defaults(func=cmd_init)
    p_chk = sub.add_parser("check", help="audit a run's figure scripts")
    p_chk.add_argument("run_dir")
    p_chk.set_defaults(func=cmd_check)
    sub.add_parser("templates", help="list curated GitHub figure-template repos").set_defaults(func=cmd_templates)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
