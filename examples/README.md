# CableSim 入门算例

[返回项目首页](../README.md) · [English quick start](../README.en.md)

以下命令在仓库根目录用 PowerShell 执行。先按[快速开始](../README.md#quick-start)编译 C++ 命令行程序。每次复算建议使用新的输出目录，方便保留已有结果。

```powershell
$solver = ".\build\quickstart\Release\dynamics_solver_run_case.exe"
```

<a id="vertical"></a>
## 10 m 竖缆的四组对照

为什么水不流动，张力仍会出现峰值？竖直放置的缆索起初没有拉伸，自重会让它下落并拉紧。采用静力初始化时，求解器先寻找受力平衡的缆形，再从该状态开始时间积分。

四组都使用 20 个只受拉的轴向单元，线密度 1 kg/m，水中净重 1 N/m，EA 为 10 kN。上端固定，下端自由，不计附加质量、弯曲刚度和海床接触。对比时每隔 0.01 s 保存一帧。

| 输入 | 与哪一组对比 | 首段张力采样最大值 | 5 s 时的首段张力 |
| --- | --- | ---: | ---: |
| [横流](vertical/flow.json) | 基准，流速 0.5 m/s，步长 1 ms | 19.8288 N | 11.9627 N |
| [静水](vertical/still.json) | 相比横流，仅流速改为零 | 17.5602 N | 10.0519 N |
| [静水平衡](vertical/stillBalanced.json) | 相比静水，先求静力平衡 | 9.7500 N | 9.7500 N |
| [横流细步长](vertical/fine.json) | 相比横流，步长减半，输出间隔改为 20 步 | 20.0947 N | 11.9628 N |

```powershell
& $solver --case-config examples/vertical/flow.json --output build/check-flow
& $solver --case-config examples/vertical/still.json --output build/check-still
& $solver --case-config examples/vertical/stillBalanced.json --output build/check-balanced --require-static
& $solver --case-config examples/vertical/fine.json --output build/check-fine
```

下面的命令直接从输出中提取表格里的两个数值。

```powershell
foreach ($case in "flow", "still", "balanced", "fine") {
    $rows = Import-Csv "build/check-$case/summary_history.csv"
    $peak = $rows | Sort-Object { [double]$_.fairlead_tension } -Descending | Select-Object -First 1
    [pscustomobject]@{
        Case = $case
        Frames = $rows.Count
        PeakN = $peak.fairlead_tension
        FinalN = $rows[-1].fairlead_tension
    }
}
```

每组应有 501 帧。静水平衡组中，`summary.json` 的 `initialization.mode` 应为 `static`，支点反力 `support_reaction_N` 的竖向分量约为 10 N。首段张力对应首段中点，距缆口 0.25 m，对应的下方缆长为 9.75 m。这解释了两个读数之间的差别。

<a id="seabed"></a>
## 10 m 缆索的触底与离床

[输入文件](seabed.json) · [动画](../docs/media/seabed.svg) · [触底过程慢放](../docs/media/seabed.mp4)

固定端位于原点，自由端从 (−8, 0, −6) m 出发，水流沿 +X 方向，流速为 1.25 m/s。平坦海床位于 Z = −7.5 m。本例采用法向接触，未启用摩擦和附加质量。接触间隙从节点中心线算起。

```powershell
& $solver --case-config examples/seabed.json --output build/seabed
python tools/dynamics_solver_report/render_report.py --input build/seabed --output build/seabed/report.html

$contact = Import-Csv build/seabed/nodes_history.csv |
    Where-Object { $_.node -eq "20" -and [double]$_.contact_normal_force -gt 0 }
$contact | Select-Object -First 1 -Last 1 -Property time, z, contact_normal_force
```

首页动画使用 `nodes_history.csv` 的 21 个节点，每 0.05 s 取一组坐标，按相邻帧插值显示。右图显示末端节点 20 的 Z 坐标加 7.5 m。按原始输出每 0.01 s 检查一次，末端首次和最后一次测得正法向力的保存帧分别为 **5.26 s** 和 **6.81 s**。这两个时间受采样间隔影响。

如果要研究两点同时接触时的黏滑转换，可继续看[相邻两点贴床算例](../work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md)。[MoorDyn-C 对照](../tools/f14_moordyn/README.md)另用 3 m 竖缆，不能直接与本例比较峰值。
