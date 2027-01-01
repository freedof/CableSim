# F14-1 / 2 / 4：MoorDyn-C 定长湿缆对照

仅用本机 CLI，不加载工作台、数据库、用户工况或模型服务。每次运行使用一个**不存在**的输出目录；所有求解子进程的工作目录都在其下。只将参数、算例和结果写到新目录。两边独立推进，不向求解器提供解析解。

## 本机复算

先按[快速开始](../../README.md#quick-start)编译求解器。复算时请区分以下已知限制与新出现的失败：

- 定长矩阵共 54 次运行（含参考程序），53 次通过。静水二次杆 24 段、0.25 ms 在 0.00525 s 后未收敛；保持网格不变，0.125 ms 通过。不要把失败组的末帧当成稳态解。
- 静力初始化 6 组通过。平衡脚本的 `$out` 指上面定长矩阵的输出目录，需要其中的 MoorDyn 末态。
- 动态主矩阵 18 组中，3 组触底峰值超过筛查阈值。另做 9 组触底复算，最细一组峰值差约 0.000472 N；这不能替代网格收敛检查或实测验证。

在仓库根目录用 Windows x64 Python 3.13，仅首次创建虚拟环境并安装 [MoorDyn 2.7.2](https://pypi.org/project/moordyn/2.7.2/)：

~~~powershell
py -3.13 -m venv build/f14-moordyn/.venv
& build/f14-moordyn/.venv/Scripts/python.exe -m pip install --only-binary=:all: moordyn==2.7.2
~~~

运行 54 次计算，读回原始结果并生成中文报告。求解器可显式指定其他兼容版本；SHA-256 写入清单。示例中的复算目录名每次须不同。

~~~powershell
$py = 'build/f14-moordyn/.venv/Scripts/python.exe'
$out = 'build/f14-moordyn/recheck-01'
$exe = 'build/quickstart/Release/dynamics_solver_run_case.exe'
& $py -B -X utf8 tools/f14_moordyn/compare.py --solver $exe --out $out
& $py -B -X utf8 tools/f14_moordyn/analyze.py $out
~~~

两条命令分开执行。前者在矩阵跑完后，有求解失败便返回非零；仍须执行后者。后者会为失败项保留日志末段、停止时刻及空白指标，生成报告后遇未通过项也返回非零。参考数据缺失、输入不匹配、历史帧截断时不可给出通过结论。可在不重算的情况下重新分析同一套原始文件，重写该套的派生报告。

## 比较口径

- 物理量及矩阵见 compare.py。直径由实测目标湿重与线密度反推，确保本机显式湿重与 MoorDyn 的结构自重减浮力相等。法向、切向阻力使用直径、圆周长两种投影尺度。关闭附加阻尼。水域均匀，全长浸没。
- [MoorDyn 输入参考](https://github.com/FloatingArrayDesign/MoorDyn/blob/v2.7.2/tests/Mooring/lines.txt)；[水动力与惯性](https://github.com/FloatingArrayDesign/MoorDyn/blob/v2.7.2/source/Line.cpp)；[时间积分](https://github.com/FloatingArrayDesign/MoorDyn/blob/v2.7.2/source/Time.cpp)。A 端为下端，B 端为固定端。沿缆输出翻转为距固定端递增。禁用初始化动力松弛，读取恒定流剖面，设置内部步长与本机主步长一致。
- 本机直线单元读取边张力；二次杆读每跨中点，不用固定端点。MoorDyn 关闭材料阻尼后用节点间距复核各段弹性张力，另将首段与 API 端点张力核对。末态还核对湿重合力、水平水阻合力及独立的平衡解。坐标相对固定端。静水二次杆只支持自身固定原点。
- 输出 50 ms 一帧。末 5 s 逐帧检查每个节点至末帧的最大距离与每段张力极差；末帧在对应参考材料坐标比较。差值均为绝对值，位置用三维欧氏距离。判定阈值在运行前写入清单，属于本算例筛查，不是行业标准。全程的采样最大差仅供定位；未检验采样间的波峰或快速瞬态。
- 结论仅限均匀、无弯曲、自由末端的两种定长平衡。三种直线单元可能共用求解路径，不能当作三套独立外部参考。不涉及收放缆、触底、真实弯曲刚度或材料非线性。

## 输出

- report.html：离线单页，内嵌所有曲线；下载链接依赖同目录的 CSV 和 JSON。
- metrics.csv：每次计算一行；md_mm / md_n 对应末帧与 MoorDyn 的最大差，ref_mm / ref_n 对应平衡值；history_mm / history_n 为全程采样到的末端位置和首段张力最大差。MoorDyn 行与自身的差为零。
- manifest.json、comparison.json：参数清单与完整绘图数据。still、current 分别保留两组所有输入、原始历史与运行日志。

## <a id="static-start"></a>F23-7a：先求静力平衡，再保持 1 s

复用前述 F14 长时计算目录（含 manifest 和对应的 MoorDyn 输出），另选不存在的输出目录。求解器须支持 `initialization.mode=static`。脚本会核对 MoorDyn 版本和物理设置，再分别运行两个程序。

```powershell
& $py -B -X utf8 tools/f14_moordyn/equilibrium.py --solver $exe --baseline $out --out build/f14-moordyn/equilibrium-recheck
```

3 m 定长缆，湿重 1 N/m、EA 10 kN，纯轴向 DER。静水与 +X 方向 0.30 m/s 均匀流各用 0.50、0.25、0.125 m 三档网格，时间步均为 0.125 ms。检查本程序第 0 帧的位置和各边张力，并每 50 ms 检查一次是否保持。以下取三档最大差值，张力按边中点比较，不拿拖点反力代替首边张力。

| 工况 | 静力迭代 | 末端相对拖点 (X, Z) / m | 相对 MoorDyn 长时末态的位置差 / m | 张力差 / N |
| --- | ---: | --- | ---: | ---: |
| 静水 | 3 | (0, −3.000450) | 4.61×10⁻¹⁰ | 2.39×10⁻⁶ |
| 均匀流 | 18 | (2.019623, −2.218855) | 8.91×10⁻⁸ | 4.50×10⁻⁸ |

`checks.csv` 的 `passed` 共 6/6。相对独立解及保持段各采样帧的位置、张力容差分别为 10⁻⁷ m、10⁻⁶ N，自由点残力及整体力差均不超过 10⁻⁷ N；与 MoorDyn 静水 40 s、有流 80 s 末态对照的容差为 10⁻⁵ m、10⁻⁴ N。

**两程序有流第 0 帧不能直接等同。** 本次 MoorDyn-C 2.7.2 的 `moor/run.log` 显示静力初始化阶段没有加入水流，进入正式计算后才加载流速文件。其初态与本程序有流平衡态最大点距约 2.166 m，启动后 1 s 相对自身初态最大点距约 0.188 m。两项分别记录为 `moor_static_m`、`moor_static_drift_m`，不计入上述通过率。静水时，两程序初态最大点距小于 1.1×10⁻¹² m。这些验证仅说明本组离散平衡和短期保持，不代表实缆或全部动态工况的精度。

## 动态专项：自由摆动、拖曳、弯曲、收放与触底

使用同一个独立环境，每次另选新目录。主矩阵包含 6 种工况、3 套离散参数、2 个求解器，另有 9 组碰底加密复测。顺序执行：

~~~powershell
$py = 'build/f14-moordyn/.venv/Scripts/python.exe'
$exe = 'build/quickstart/Release/dynamics_solver_run_case.exe'
$out = 'build/f14-moordyn/dynamic-recheck-01'
& $py -B -X utf8 tools/f14_moordyn/transient.py --solver $exe --out $out
& $py -B -X utf8 tools/f14_moordyn/transient.py --impact --solver $exe --out "$out/impact"
& $py -B -X utf8 tools/f14_moordyn/transient_metrics.py $out
& $py -B -X utf8 tools/f14_moordyn/transient_report.py $out
~~~

前两条必须成功。第三条在超限时写出 checks.csv、metrics.json 及 plot_data.json 后返回非零；仍可执行最后一条生成离线中文 report.html 与 impact/peaks.csv。缺帧或输入异常不是超限，需先排查。

- 其余物理量沿用定长对照。拖点运动在本机以逐步位置和速度表输入，MoorDyn 对每个运动步使用同一时段的端点位置差商。首段张力以每个求解器原生读数为准。自由衰减统计完整正向波峰，不强作单模态指数拟合。
- 收放组用相同行程，不假设材料映射相同。本机在入口变化，MoorDyn [按段均分自然长度](https://github.com/FloatingArrayDesign/MoorDyn/blob/v2.7.2/source/Line.hpp#L532-L573)。只核对行程、停缆时末端位置及支承力估计；主步之间有事件细分，按时间戳对齐。
- 平床只考察自由端法向碰底。MoorDyn 的 [接触系数按直径与代表长度换算](https://github.com/FloatingArrayDesign/MoorDyn/blob/v2.7.2/source/Line.cpp#L1522-L1528)，并非直接填入节点刚度。复测只计算启动后 250 ms，步步记录；主试验持续 16 s，1 ms 一帧。受力峰值差和同一时刻的力差不是同一指标。

### 触底专项：改变时间步与网格后，两套结果相差多少？

这是独立的 3 m 竖缆基准，不是演示视频中的 10 m 横流算例。纯轴向 DER 与 MoorDyn-C 2.7.2 使用相同的缆长、湿重（1 N/m）和轴向刚度（10 kN）。初始末端距平床 0.425 mm，等效末端法向刚度 3,000 N/m。记录来自上述动态专项的历史构建（求解器 SHA-256 前 8 位为 `1ac11f9a`）。

下表取 `impact/peaks.csv`：两边各自在前 250 ms 内逐步取最大法向接触力，再用未舍入的峰值求绝对差。两峰不一定出现在同一时刻。不要与主试验 `checks.csv` 中每 1 ms 采样的峰值混用。

| 单元数 | 步长 (ms) | CableSim (N) | MoorDyn-C (N) | 峰值差 (N) |
| ---: | ---: | ---: | ---: | ---: |
| 12 | 0.5 | 0.674881 | 0.562440 | 0.112441 |
| 12 | 0.25 | 0.775343 | 0.755150 | 0.020193 |
| 12 | 0.125 | 0.831300 | 0.827938 | 0.003362 |
| 12 | 0.0625 | 0.866583 | 0.864773 | 0.001810 |
| 12 | 0.03125 | 0.885447 | 0.884222 | 0.001225 |
| 24 | 0.25 | 0.527998 | 0.447263 | 0.080735 |
| 24 | 0.125 | 0.559413 | 0.549567 | 0.009846 |
| 24 | 0.0625 | 0.604985 | 0.603994 | 0.000991 |
| 24 | 0.03125 | 0.630255 | 0.630727 | 0.000472 |

固定单元数后，减小时间步使两程序的峰值更接近。但在 0.03125 ms 下，从 12 段加密到 24 段，两边的峰值均变化约 0.25 N。软件间的差值不能当作相对实测的误差，也不能据此判定网格已经收敛。后续计划用边界条件和采样方式可核对的实验数据检验计算结果。
