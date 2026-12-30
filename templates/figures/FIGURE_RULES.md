# LabAgent 插图规范(生成实验代码时必须遵守)

1. **风格统一**:每个出图脚本开头必须
   ```python
   import matplotlib.pyplot as plt
   plt.style.use("/home/tomgame/projects/MathModel-MutiAgentSystem/templates/figures/labagent.mplstyle")
   ```
   禁止手写颜色列表覆盖调色板,禁止随机颜色。
2. **确定性**:同一次运行内,同一种"基线 vs proposed"的配色、线型、标记必须一致
   (baseline = 虚线灰色系,proposed = 实线主色);禁止 `np.random` 决定样式。
3. **规格**:300 dpi,单栏宽 3.5in;图内字号由 style 统一;图例不遮数据。
4. **命名**:输出文件用语义名(`rmse_by_horizon.png`),禁止 `fig1.png`/随机名;
   每张图必须在论文中有编号引用。
5. **引用的模板仓库**(适配时保持风格,不整图照搬):
   - `garrettj403/SciencePlots` — matplotlib styles for IEEE/Science-style plots (science.mplstyle, ieee.mplstyle)(reference for mplstyle fields & palette)
   - `Phlya/adjustText` — label placement without overlaps(readability of scatter/annotated figures)
   - `JohannesSchoenberger/colmap-figures` — diagram assets in vision papers (example)(architecture/pipeline diagram composition reference)
   - `dair-ai/ML-Notebooks` — plotting patterns in ML papers(loss/metric curve style reference)
