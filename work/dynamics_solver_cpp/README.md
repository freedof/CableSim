# freedof CableSim C++ 求解器

C++ 求解器通过独立接口组织单元模型、时间积分、边界条件、环境场、外力装配和结果输出。参见[入门算例](../../examples/README.md)和[单元选型](../../docs/element-selection-guide.md)。

## 轴向材料模型

**定长二次杆的逐点材料曲线。** 在静水定长二次杆配置中，把 `line.EA` 换成下方同样的曲线对象，`model` 使用 `{"element":"quadratic-rod","axial_strain":"pointwise","mass_discretization":"consistent"}`，`topology.kind` 用 `fixed-length`。不要复制直线单元的 IMEX 选项。二次杆继续使用自己的隐式迭代、独立 EI 和湿缆载荷。仅支持全缆共用一张只受拉的表，不支持分段材料、抗压、投影、两点法、变长或拆合。

`shape.csv` 为各材料采样点的张力，`rod_history.csv` 区分缆口点值与首跨平均值。仅曲线工况在历史和 `summary.json` 另存全缆轴向储能 `axial_energy_J`（不含弯曲能）。试算超表时不外推；失败时摘要保留错误消息和最后接受的时间，`span` 从 0 开始，`material_s` 是原长坐标（m）。[可复现输入与验证](../../docs/testing.md#f25-3c3)

**定长直线单元的曲线和分段材料。** `dynamics_solver_run_case --case-config` 允许把 `line.EA` 的数值换成以下格式的对象。示例中，应变超过 1% 后斜率从 10 000 N 增至 15 000 N。注意 `strain` 为无量纲小数。

```json
{
  "model": {
    "element": "der-axial", "compression": "tension-only",
    "integrator": "imex-axial", "imex_axial_nonlinear_enabled": true
  },
  "line": {
    "EA": {"kind": "force-strain-table-v1", "points": [
      {"strain": 0, "force_N": 0},
      {"strain": 0.01, "force_N": 100},
      {"strain": 0.02, "force_N": 250}
    ]}
  }
}
```

这是配置片段。仅用于定长、固定拖点、铰接、无海床接触、只受拉、非线性 IMEX；仍需配置实际缆长、质量、几何、载荷、环境和时间。可把单元改为 `centerline-lumped`（本次验证显式设置 `model.mass_discretization: "lumped"`）或 `der-axial-bending`（可另设非负 EI），前两种无弯曲的单元必须 EI=0。不能用半隐式欧拉直接跑曲线，程序不会静默更换积分器。曲线仅允许一份配置，不能用 `--ea` 覆盖。原数值 EA 工况保持原路线。[工作台和工程材料库](../../tools/dynamics_solver_web_viewer/README.md#f25-3d-拉力曲线)可导入该表，收放缆尚未接入曲线。

对 10 m 缆，可在上例的 `line` 里补入下面两个字段。前 5 m 继承基础拉力表，后 5 m 改成常数 EA。也可反过来在 `line.EA` 填数值、某个 `materials[].EA` 填整张表；不同段允许不同表。分界 `end` 是从拖点起算的累计原长，必须落在节点上，最后一段必须覆盖到缆末端。

```json
{
  "materials": [{"name":"rope"}, {"name":"linear", "EA":10000}],
  "sections": [{"end":5, "material":"rope"}, {"end":10, "material":"linear"}]
}
```

结果 `case.json` 中每个材料均写出实际采用的 EA 或完整曲线。越界时分段号、边号从 0 起算，错误信息同时标明材料名。见[分段及动态验证](../../docs/testing.md#f25-3c2)。

曲线写入结果 `case.json`，末态轴向储能见 `summary.json` 的 `axial_energy_J`。设 `--history-interval 1` 输出逐步高精度历史；数值 EA 的非线性 IMEX 可加 `--axial-diagnostics` 进行同精度对照。两者在 `summary_history.csv` 追加轴向储能 (J)、最后的力残差和门槛 (N)、修正轮数、被拒的越界试算次数；第 0 帧无迭代，后四项为零。确实无法回到表内时，进程非零退出，结果仅到最后有效帧。见[动态测试及复现](../../docs/testing.md#f25-3c)。

[分段线性轴向材料](include/dynamics_solver/model/axial_force_curve.h)使用 `AxialForceCurve` 接收无量纲应变和拉力（N），或用 `readAxialCurveCsv` 读取[参考表](tests/data/f25_linear_reference.csv)。CSV 第一列用百分数，第二列用 N。要求从 (0, 0) 开始，2～256 个点，两列均严格递增。负应变不受压，超过末点拒绝。每次查询独立返回力、切线和单位原长储能；`sample` 还给出从 0 开始的区间号。CSV 供探针或验证脚本使用，求解输入直接内嵌规范化后的点。

在本目录用 PowerShell 验证：以下输入给探针的是**无量纲应变**，例如 0.00003 对应 CSV 中的 0.003%，本表返回 3 N。[详细测试与复现](../../docs/testing.md#f25-3b)

```powershell
'0','0.00003','0.0001' | & .\build-msvc\Release\dynamics_solver_axial_curve_probe.exe tests/data/f25_linear_reference.csv
```

三种直线单元和二次曲线杆共用 [轴向材料响应](include/dynamics_solver/model/axial_material.h)。`evaluateAxialMaterial` 返回有符号轴向力（N）、对应变的切线（N）和单位原长储能（J/m）。直边轴向刚度取切线除以原长，几何刚度取当前轴向力除以当前长度；二次杆仍按各自的应变算法积分。此阶段仍只接受数值 EA，不支持厂家拉力曲线输入。[回归步骤](../../docs/testing.md#f25-3a)

二次曲线杆支持[固定长度静水卸载](cases/f18_fixed_wet/README.md)：通过普通 JSON 水环境、线材和末端力配置运行；输出实际中心线、缆口点张力、首跨平均张力、水阻与牵引历史。此入口不做收放缆。

四种单元均可显式选用 `-bilinear` 材料变体。`model.compression_ratio` 给出受压/受拉轴向刚度之比；只对新名称生效，现有工况不必改。直边的 `edges.csv`、`edges_history.csv` 和二次杆的 `shape.csv`、`bands.csv` 对新变体另存有符号轴力 `axial_force_N`（负值为压）；直边摘要的 `axial_energy_J`、二次杆历史的 `axial_J` 包含受压储能。[选型与输入示例](../../docs/element-selection-guide.md)

二次单元可用 `time.raw_tolerance_ms2` 设置未缩放加速度修正差的接受门槛（有限正数，默认 `1e-7` m/s²，须严格小于门槛）。这不是位置精度。试验选项 `model.bending_coordinates: "neighbor-differences"` 用相邻控制点的坐标差计算弯曲导数；省略或填 `"absolute"` 沿用原写法。两项设置在拆边后均保持不变。

二次单元的可选诊断 `output.trace_nominal_step` 指定一个从 1 开始的常规步。只在该步写出每次试算开始时的材料结点和实际控制系数（`trace_knots.csv`、`trace_controls.csv`，可往返还原的精度）及 `trace_iterations.csv`（未缩放误差、最差控制点、隔轮修正差、首跨最小伸长比、缆口弯曲力）。试算失败仍保留日志；试算不是已提交的物理历史。省略此项不生成诊断文件。

二次单元可用 `model.bending_quadrature: "local-gauss5"` 开启试验性的局部弯曲积分；省略或写 `"gauss5"` 使用原五点。在每次试算的当前形状上，根据材料切线在区间内的变化与其最小模之比决定是否二分，只细分积分区间，不增加自由度。弯曲力及弯曲能使用同一规则；轴向力、质量和输运、材料段平均弯矩的积分保持原样。这不是时间步控制，不保证高度压缩的动态步能收敛。

二次单元可用 `time.max_iterations` 设置每个时间步的最大内力迭代次数（正整数，默认 100，历史设置为 40）。达到收敛门槛即提前结束；超过次数仍不收敛则拒绝该步。此选项不调整时间步或收敛容差，也不改变其他单元的迭代策略。

试验选项 `time.relax_reversals: true`（默认关闭）：连续两轮修正方向反转且误差下降慢时，该步剩余迭代采用 `time.reversal_weight` 倍修正（默认 0.5，可选范围 0 < 系数 ≤ 1）。配置此系数须同时开启反转松弛；拆边和子步重试继承该系数。验收仍看原始未缩放误差，不加物理阻尼。开启时额外输出 `iterations.csv`；历史字段 `half_updates` 记录进入松弛模式后的更新次数，不表示所用系数一定是 0.5。

独立选项 `time.max_retry_halvings` 为 0–8 的整数，默认 0（不重试）。非零时仍先试原步，只有达到内力迭代上限才把该事件前或事件后的区间分半。两个子区间连同该常规步剩余部分须全部成功；任一达到下限仍失败，整步撤回。启用时 `iterations.csv` 的 `accepted` 表示单次试算收敛，`nominal_committed` 表示整个常规步提交；只有两者同时为 1 的子步实际生效。配置错误和退化几何异常不通过重试放行。

三维二次单元是可选的受限求解路线：使用相同的 `dynamics_solver_run_case --case-config INPUT.json --output DIRECTORY`，在 JSON 中选择 `model.element: "quadratic-rod"`。使用数值材料结点和初始位置、材料速度样点（两端及每跨的材料中点）。导缆口空间固定，运动学决定入口材料速度；支持无外载、常速放缆或停缆，不继承普通工况的水动力等默认值，不支持的字段会报错。输出为 `shape.csv`、`bands.csv`、`rod_history.csv` 和输入快照；此路线不使用旧节点历史文件格式。输入生成、计算结果和复算命令。

## 核心接口

- `DynamicsSolver` 调度核心；
- `SimulationState` 内部状态，采用接近 SoA 的数组结构；
- `InternalModel` / `TimeIntegrator` / `ForceAssembler` / `BoundaryCondition` / `EnvironmentField` 接口；
- mock 测试组件，用于验证核心调度闭环。

集中质量线的基本配置：

- element model: `CenterlineLumped`；
- integrator: `SemiImplicitEuler`；
- topology: 固定长度单根线；
- boundary: 固定拖点；
- environment: 静水 / 常量流；
- force models: 湿重、Morison 阻力、线性阻尼；
- internal force: 轴向张力，默认只受拉不承压；
- run entry: `dynamics_solver_run_case`，支持命令行参数，不需要改源码切换时长和来流；
- output: `case.json` + final snapshot + sampled history；
- validation: 基础物理单元测试、静水解析张力验证、dt 稳态一致性验证、常量来流趋势验证。

结果报告工具：

- 输入任意 solver 输出目录；
- 读取 `case.json`、`line.csv`、`edges.csv`、`summary.json`，并在存在历史 CSV 时读取 `nodes_history.csv` / `edges_history.csv` / `summary_history.csv`；
- 生成单文件 `report.html`；
- 支持 3D 线形查看、z=0 海面参考面和瞬态历史播放；
- 显示张力、应变、曲率、速度等沿弧长分布；
- 根据可用字段执行验证规则，没有规则时也能作为通用查看器使用。

轴向隐式计算有两条路线：4A 保留可拉伸轴向应变和张力，用 IMEX 轴向隐式处理高 EA 带来的刚性；4B 新增 `DerAxialBending`，把 DER 弯曲力作为显式柔项接入。XPBD 不作为当前高保真缆求解器主路径，只保留为未来可微/embodied 仿真的可能出口。

## 目录结构

```text
include/dynamics_solver/core      基础类型、状态、配置、诊断
include/dynamics_solver/model     单元模型、拓扑、属性场
include/dynamics_solver/physics   环境场、边界条件、外力模型
include/dynamics_solver/time      时间积分策略
include/dynamics_solver/io        CSV/JSON 输出
tests                             框架测试、物理测试和回归验证
apps                              demo 和通用运行入口
```

## 当前策略枚举

`SolverCase` 中已经预留这些策略枚举：

- `ElementModelKind`: `CenterlineLumped`, `DerAxial`, `DerAxialBending`, `DerFull`, `CosseratRod`；
- `IntegratorKind`: `SemiImplicitEuler`, `ImexAxial`, `ImexXpbdAxial`, `Mock`；其中 `ImexXpbdAxial` 是历史预留名，当前主线使用 `ImexAxial`；
- `BoundaryConditionKind`: `FixedPoint`, `PrescribedMotion`, `Platform6DofTowPoint`, `SlidingPayInOut`, `EndBodyCoupled`；
- `TowConnectionKind`: `Pinned`, `AppliedBendingMoment`, `ClampedTangent`, `FairleadPulley`；当前只启用 `Pinned` 和 `AppliedBendingMoment`，后两者为预留；
- `EnvironmentFieldKind`: `StillWater`, `ConstantCurrent`, `DepthProfileCurrent`, `GridCurrent`, `TiledGridCurrent`；
- `TopologyMode`: `FixedLength`, `ActiveLength`, `PayoutRetrieval`, `DynamicRemesh`。

预留的策略不作为可用求解选项。

### 外部网格初始构型

通过 `--case-config` 输入已重采样的全局节点，顺序为固定拖点至自由末端，单位 m。以下为替换现有工况的几何段，配合位于原点的固定拖点：

```json
{
  "geometry": {
    "line_length": 1.5, "ds": 1,
    "initial": {
      "kind": "polyline", "rest_mode": "unstrained",
      "positions": [[0,0,0], [1,0,0], [1,0,-0.5]]
    }
  }
}
```

仅支持定长的集中质量直线、纯轴向 DER、带弯曲 DER。2 至 100001 个节点，首点须与固定拖点一致，不接受 `tip_offset`。相邻点弦长须大于 1e-12 m 且不超过 `ds`（允许舍入误差），不会再按总长重新划分。

- `unstrained`：每条边按自身弦长设原长，`line_length` 必须与弦长之和相符。初始轴向力为零不代表弯曲力或湿重为零。
- `specified`：未给逐段原长时仍均分材料总原长 `line_length`。例如改为 1.6 m，原长各 0.8 m；EA=1000 N、只受拉时，两段初始张力为 250 N、0 N。
- 非均匀网格可在 `specified` 下指定 `geometry.initial.rest_lengths`，单位 m。每条边一个正原长，均须大于 1e-12 m，总和与 `line_length` 相符。如改为 `[0.96,0.64]` 且总长仍为 1.6 m，中间节点的材料位置为 0.96 m，首边初始张力约 41.667 N。材料坐标、质量和既有载荷模型均使用实际区间。

设置正的历史输出间隔后，可用 `nodes_history.csv` 和 `edges_history.csv` 的第 0 步核对坐标、原长、应变和张力。见 [输入回归](tests/run_case_polyline.py)。

### 初始静力平衡

在嵌套输入根级设置 `initialization.mode`，根据试验的起始状态选择：

| 选项 | 第 0 帧之前 | 适用场景 |
| --- | --- | --- |
| `given`（默认） | 直接使用给定的几何，不求平衡，不追加诊断字段 | 保留旧算例，观察放手后受湿重拉伸的过程 |
| `static` | 按工况设置的来流及初始外载求平衡 | 已在该水流中平衡的缆 |
| `static-still-water` | 仅在平衡迭代中将水流速度与加速度置零，保留湿重、海床和其他初始载荷 | 静水中已悬垂的缆，从 0 s 起施加工况来流 |

两种平衡方式均不改变输入几何文件、材料参考长度或设定流速。静水起算不会自动添加流速斜坡。若工况来流为零，两种平衡初态应一致。仅这两种模式可选以下参数（示例为默认值）：

```json
{
  "initialization": {
    "mode": "static",
    "max_iterations": 100,
    "force_tolerance_N": 1e-7,
    "position_tolerance_m": 1e-9
  }
}
```

- 定长、自由末端。三种直线单元可用静水或均匀来流；定长湿二次杆仍限静水、固定铰接拖点和无床。各路线原有材料、时间步、惯性及载荷限制仍生效，不支持收放或历史续算。
- 直线单元可指定从静止起动的拖点或平台。以轨迹在 0 s 的实际导缆口位置求解，初速度大小须不超过 1e-12 m/s，平台转动和安装偏移也计入。后续轨迹照常执行。非零初速下的稳态拖曳不属于静力平衡。可组合点力、分布载荷与固定锚点弹簧；施加端弯矩限弯曲 DER、IMEX 和正 EI。
- 有床时法向刚度须为正；无摩擦可用平面或规则网格，沿用动力接触的垂向穿透和局部法向。网格需覆盖初猜和最终平衡位置，越界不外推。固定长度的一致质量接触仍不支持。
- **平床静摩擦**：给定初态中触床或低于床面的自由节点以原 X、Y 为粘着位置。只在法向支撑为正且所需切向反力不超过静摩擦上限时，才将粘着位置交给动力计算。如果平衡时出现没有锚点的新接触、原接触脱床或超限，拒绝该粘着方案。此时宜给出合理的铺床初态，或按 given 模式模拟落床过程。失败不代表其他铺设过程也没有平衡解。
- 在正式第 0 帧前固定时钟和材料坐标，按初始时刻取外载，重算每次试形后的水阻。无床、无弹簧且铰接时可先由外载估计方向，再用带回退的静力迭代求解。实际张力来自原单元本构。迭代不计入 `time.max_steps`。若要观察突然放手或突然加载的真实启动过程，请保留 given 模式。
- `summary.json.initialization` 输出迭代数、最大自由残力及其自由点编号（杆为控制点）、总力平衡误差、末次最大移动量、支座对缆的反力向量（世界坐标，N）。这些只代表初态，不是末帧。开启历史输出后在第 0 帧看平衡缆形和张力。未收敛时在创建历史文件前失败，不自动切换为 given。
- [验收边界和数值](../../docs/testing.md#f23-static) · [MoorDyn 对照](../../tools/f14_moordyn/README.md#static-start)。

工作台与助手：在建模草稿的「求解与输出 → 初始状态」选择起算方式，或告诉助手“先求静水平衡，再施加原来的横流，只改起算方式”，核对修改后确认。点「预览静力平衡」后，右侧显示相对拖点的 XZ、YZ 或 XY 投影、沿材料长度的张力、支反力和收敛详情。中央三维视图仍展示输入几何。直线单元按边中点取张力，二次杆按材料点取样。预览不写回几何、不保存工况、不创建任务。只有保存版本并正式运行时，才用保存的参数重新求平衡并推进时间。

命令行附加选项（两者互斥，均要求输入明确选择 static）：

- `--static-preview`：只求初态，强制输出第 0 帧，成功返回 `run_status=preview_ready`、`completed=false`、`step_count=0`，不冒充完整计算。
- `--require-static`：正常计算并要求静力初始化。工作台还会检查可执行程序是否支持这两个选项。默认起算方式不要求新选项。

## 定长缆分段材料

[两段串联受拉](cases/f23_material_sections/two_materials.json)可直接交给 `--case-config`。均匀缆不必修改。分段时在 `line` 同时提供：

- `materials`：具名属性表，`name` 唯一。支持覆盖 `mass_per_length`、`wet_weight_per_length`、`diameter`、`EA`、`EI`、`damping_per_length`、`Cd_n`、`Cd_t`、`Ca_n`、`Ca_t`。省略项继承命令行覆盖后的基础属性，`added_mass_enabled` 是全缆开关。
- `sections`：从拖点开始，按未伸长材料坐标依次给出 `end`（m）与 `material`（材料名称）。各终点严格递增、与网格节点重合，末段覆盖至 `line_length`。求解器拒绝跨界单元，不自动挪动分界。

适用于固定拖点、定长的集中质量线、轴向 DER、弯曲 DER，只有弯曲 DER 支持非零 EI。分段属性随求解快照保存。详见交界处理与验证。

## 构建和测试

```powershell
cmake -S . -B build-msvc -G "Visual Studio 16 2019" -A x64
cmake --build build-msvc --config Release
ctest --test-dir build-msvc -C Release --output-on-failure
```

## 运行算例

给定位姿的船上导缆口使用 `boundary.tow_point.motion.kind = "platform-pose"`；传入船体安装偏移和带时间戳的平台位置、横滚/俯仰/偏航角即可。导缆口位置、速度、加速度由求解器计算，历史中节点 0 就是运动缆口。见 [F05 配置与完整往返](cases/f05_platform_pose/README.md)。不求解船体受缆力后的运动。

运行默认集中质量工况：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --output run_output
```

运行静水 100 s：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --current-x 0 --t-end 100 --dt 0.01 --output run_still_water_100s
```

运行 0.5 m/s 常量来流 100 s，并每 100 步写一帧历史：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --current-x 0.5 --t-end 100 --dt 0.01 --history-interval 100 --output run_current_0p5_100s
```

运行“初始竖直下垂 + 0.5 m/s 常量来流”100 s，用于观察从竖直初始状态被来流逐步吹偏并收敛到稳态形状的过程：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --initial-geometry vertical-down --current-x 0.5 --t-end 100 --dt 0.01 --history-interval 100 --output run_current_0p5_vertical_100s
```

运行纯轴向 DER 工况：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --initial-geometry vertical-down --current-x 0.5 --t-end 10 --dt 0.01 --history-interval 500 --output run_4a_current_0p5_10s
```

运行带弯曲的 DER 工况：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial-bending --integrator imex-axial --ei 0.05 --initial-geometry vertical-down --current-x 0.5 --t-end 10 --dt 0.01 --history-interval 500 --output run_4b_current_0p5_10s
```

运行规定运动拖点，例如拖点以 0.2 m/s 沿 x 方向匀速运动：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --boundary prescribed-motion --tow-motion constant-velocity --tow-vx 0.2 --element-model der-axial --integrator imex-axial --t-end 5 --dt 0.01 --history-interval 100 --output run_motion_tow_constant_velocity
```

运行简谐拖点，例如 x 方向振幅 0.5 m、频率 0.2 Hz：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --boundary prescribed-motion --tow-motion sinusoidal --tow-amp-x 0.5 --tow-frequency-hz 0.2 --element-model der-axial-bending --integrator imex-axial --ei 0.05 --t-end 10 --dt 0.01 --history-interval 100 --output run_motion_tow_sinusoidal
```

运行 CSV 拖点轨迹，CSV 至少包含 `time,x,y,z`，可选包含 `vx,vy,vz,ax,ay,az`：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --boundary prescribed-motion --tow-motion csv --tow-csv tow_trajectory.csv --element-model der-axial --integrator imex-axial --t-end 10 --dt 0.01 --history-interval 100 --output run_motion_tow_csv
```

运行 5B 端部弯曲力矩边界。当前只支持 `DerAxialBending + ImexAxial`，输入弯矩会转换成拖点附近节点的等效力偶：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial-bending --integrator imex-axial --ei 0.1 --tow-connection applied-bending-moment --tow-moment-z 0.25 --t-end 1 --dt 0.01 --history-interval 20 --output run_5b_tow_moment
```

运行 6A 平面海床法向接触。接触作为显式外力进入 `ForceAssembler`，不会改变 IMEX 轴向隐式矩阵。

**接触位置**：工作台“海床形态 / 法向接触”中的接触位置与参数基准是两个独立选项。旧输入省略 `contact.normal.geometry` 或使用 `centerline`，以节点中心低于床面的竖向距离作为穿透。选 `surface` 时，以当前节点到床面局部切平面的法向距离与缆索半径比较。比如直径 20 mm，平床上中心高 10 mm 刚好触床，9 mm 时压入 1 mm。触床但未压入不施加法向力，收放缆拆合保护已视为接触。

JSON 示例（另需配置海床）：`{"line":{"diameter":0.02},"contact":{"normal":{"geometry":"surface","stiffness":3000,"damping":0}}}`。CLI 对应 `--diameter 0.02 --contact-geometry surface --contact-stiffness 3000 --contact-damping 0`。也可与下方单位参考长度基准一起使用。外表面模式必须明确给出正外径（m），使用已装配的边直径，材料分界取两侧较大者。这里假设水动力直径也是接触外径，不额外改变阻力、质量或湿重。结果 `case.json` 新模式记录 `contact_geometry` 与 `contact_radius_source`。仍按节点取样，不检测单元内部凸脊。[对照验证](../../docs/testing.md#f24-surface)。

旧 JSON 省略 `contact.normal.basis` 或指定 `per-node`，仍按每个节点的 `stiffness`（N/m）和 `damping`（N·s/m）计算。新方案在平床或高程网格上显式选用单位**参考**长度参数，例如：

```json
{
  "environment": {"seabed": {"enabled": true, "z": -12}},
  "contact": {"normal": {
    "basis": "per-reference-length",
    "stiffness_per_length": 12000,
    "damping_per_length": 20
  }}
}
```

等价 CLI 片段：`--seabed-z -12 --contact-basis per-reference-length --contact-stiffness-per-length 12000 --contact-damping-per-length 20`。刚度（N/m²）必须为有限正数，阻尼（N·s/m²）非负，省略为零。不能混用两套字段，显式零值也不能混填。直接运行旧版程序可能忽略新字段；工作台对新配置额外传递基准选项，防止旧程序静默忽略接触。

每条有效边按本步未伸长长度各分一半给两端。例如相邻边长 0.2、0.3 m，中间节点代表 0.25 m，等效刚度 3000 N/m、阻尼 5 N·s/m。首末节点只有一侧；离床节点不把载荷转给相邻点。只调整法向系数，不改变穿透定义、切向阻尼或摩擦系数。结果 `case.json` 仅在新模式写 `contact_normal_basis`、`contact_stiffness_per_length` 和 `contact_damping_per_length`，旧模式保留原字段。见[凹沟网格对照](../../docs/testing.md#f24-normal-basis)。

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --initial-geometry vertical-down --initial-tip-offset-x 0.02 --element-model der-axial-bending --integrator imex-axial --compression linear --seabed-z -4.5 --contact-stiffness 5000 --contact-damping 200 --line-length 5 --ds 0.25 --t-end 5 --dt 0.0005 --history-interval 500 --output run_6a_flat_seabed_contact
```

6B 开始支持规则网格数值海床。网格文件是纯文本数字流，支持空格/换行/逗号分隔和 `#` 注释；前 6 个数字依次为 `x0 y0 dx dy nx ny`，后续 `nx * ny` 个高度值按 `y` 行、每行 `x` 从小到大排列：

```text
# x0 y0 dx dy nx ny
-2 -2 1 1 5 5
-4.7 -4.6 -4.5 -4.4 -4.3
-4.7 -4.6 -4.5 -4.4 -4.3
-4.7 -4.6 -4.5 -4.4 -4.3
-4.7 -4.6 -4.5 -4.4 -4.3
-4.7 -4.6 -4.5 -4.4 -4.3
```

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --initial-geometry vertical-down --initial-tip-offset-x 0.02 --element-model der-axial-bending --integrator imex-axial --compression linear --seabed-grid seabed_grid.txt --contact-stiffness 5000 --contact-damping 200 --line-length 5 --ds 0.25 --t-end 5 --dt 0.0005 --history-interval 500 --output run_6b_grid_seabed_contact
```

在 `run_case` 中，`contact.friction.enabled: true`（JSON）和 `--seabed-friction`（CLI）遵循同一规则：统一、静、动三个系数全部省略时，统一系数取 **0.3**，静、动摩擦均用它；未开启摩擦则不补。显式给出系数时不注入默认值：每一相优先用自身的正系数，再用正的统一系数，最后用另一相的系数。只给一个正系数时两相共用；显式统一系数为零且无其他正系数时无摩擦。0.3 是兼容默认值，不是特定海床的标定值。

6C 支持海床切向摩擦。摩擦默认关闭；可通过 `--seabed-friction` 开启，或通过 `--seabed-friction-coefficient VALUE` 设置兼容统一摩擦系数并自动开启。法向接触仍作为 `SeabedContactForce` 进入 `ForceAssembler`；切向摩擦在时间步积分和边界同步后由海床接触约束阶段处理。stick 节点会保存切向粘着锚点，并在 `|F_required| <= mu_s * N` 时约束节点不沿海床切向漂移；超过静摩擦上限或存在明显切向滑移时进入 slip，并按 `mu_k * N` 做动摩擦速度修正。`--seabed-static-friction-coefficient` 和 `--seabed-dynamic-friction-coefficient` 可分别设置 `mu_s` 与 `mu_k`；未设置时回退到 `--seabed-friction-coefficient`。`--seabed-tangential-damping` 保留为参数入口，`--seabed-friction-regularization-velocity` 作为 stick/slip 速度阈值：

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --initial-geometry horizontal-x --element-model der-axial-bending --integrator imex-axial --compression linear --seabed-z -4.5 --contact-stiffness 5000 --contact-damping 200 --seabed-friction-coefficient 0.3 --line-length 5 --ds 0.25 --t-end 20 --dt 0.0005 --history-interval 500 --output run_6c_flat_seabed_friction
```

7A-1 增加通用显式外载荷入口。节点集中力、弧长分布力和节点弹簧阻尼连接都作为 `ForceModel` 进入 `ForceAssembler`，不改变 `BoundaryCondition`、`InternalModel` 或 `TimeIntegrator`。节点集中力使用 `--nodal-force NODE FX FY FZ`；弧长分布力使用 `--distributed-force S0 S1 FX FY FZ`，其中力单位为 N/m，并按节点代表弧长区间与 `[S0, S1]` 的重叠长度分配；弹簧阻尼连接使用 `--spring-damper NODE AX AY AZ K C`，表示节点到固定锚点 `(AX, AY, AZ)` 的显式软连接，默认零原长且阻尼参考速度为零时 `F = -K(x-anchor) - C v`。弹簧阻尼不是强约束，刚度过大时需要减小 `dt` 或改用真正的边界条件。7A-2 在 `summary.json` 和 `summary_history.csv` 中增加外载荷诊断，记录集中力、分布力、弹簧阻尼力和用户外载荷合力，以及各类最大节点外载荷；这些字段用于数值检查和后续报告可视化。7A-3 增加外载荷时间调制：`*-ramp` 表示从 `T0` 到 `T1` 的线性尺度变化，`*-sine` 表示 `offset + amplitude * sin(2*pi*frequency_hz*t + phase)`，常量命令保持旧行为。

**弹簧自由长度（原长）**：工作台在“外部载荷 → 弹簧阻尼”中设置，JSON 字段为 `loads.spring_dampers[].rest_length`，单位 m，须为非负有限数。命令行在对应弹簧后追加 `--spring-rest-length L0`，只作用于前一个弹簧。省略或填 0 均沿用旧公式；非零值随配置输出到 `case.json`。使用非零原长时请同步更新求解器与工作台。

- 设节点到固定锚点的距离为 L，方向 e 由锚点指向节点。节点受力为 `scale(t) * [-K (L - L0) e - C (v - anchor_velocity)]`。阻尼作用于三维相对速度；`anchor_velocity` 只给出阻尼参考速度，不让锚点移动。
- 弹簧可拉也可压，与缆本身的受压选项无关。正原长弹簧受力生效时，若两端重合，方向不确定，求解器会报错。
- 例：在 10 m 的水平直缆、40 个单元、末端静止的初态下，`--spring-damper 40 11 0 0 100 2 --spring-rest-length 1` 对应距离与原长均为 1 m，弹簧初力为 0 N。去掉原长选项则为 +100 N（X 向）。在 `summary_history.csv` 中查看 `external_spring_force_total_x/y/z`，该量是所有弹簧阻尼外力之和，不是缆的轴向张力。

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --line-length 5 --ds 0.25 --t-end 2 --dt 0.001 --nodal-force 20 1 0 0 --distributed-force 1 3 0 0 0.5 --spring-damper 20 5 0 -4 10 2 --output run_7a_external_loads
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --line-length 5 --ds 0.25 --t-end 2 --dt 0.01 --history-interval 10 --nodal-force-ramp 20 0 0 -4 0 2 0 1 --distributed-force-sine 1 2 0 0 1 1 0.5 0.25 0 --output run_7a_time_varying_loads
.\build-msvc\Release\dynamics_solver_run_case.exe --case-config cases\7b_config_equivalence\time_varying_load.json --output run_7b_time_varying_from_config
```

8A-1 增加给定速度和移动第一边的收放缆最小实现；8A-2 在同一 `LineTopology` 路线上增加跨节点释放/回收。`--topology payout-retrieval` 启用该拓扑；`--payout-speed VALUE` 设置收放速度，正值表示放缆、负值表示收缆；`--payout-speed-ramp T0 T1 SCALE0 SCALE1` 可让基准收放速度按 ramp 系数平滑启动或停止；`--payout-initial-first-edge-length VALUE` 设置初始第一边参考长度；`--payout-min-first-edge-length VALUE` 设置最小可分辨第一边参考长度。若未显式设置最小值，默认按 `max(0.2 * ds_eff, 5 * |u| * dt, 0.05m)` 估算并不超过第一边名义长度。放缆时第一边先连续增长；当超过一个名义边长且多出的长度达到最小边长后，释放新节点并拆成“部分第一边 + 名义相邻边”。新节点的位置、速度和加速度按释放前长边的材料长度比例插值，使两条子边继承未拆分长边的统一应变和线性速度场。收缆时第一边短于最小值后回收节点，并把该短边和下一边合并。两种事件都保持总参考长度按 `u * dt` 连续变化。

8A-3 增加可选的拓扑事件局部子步。`--payout-event-substepping` 开启后，正常阶段仍使用 `--dt`；求解器预测第一边到达释放/回收阈值的时刻，在事件前后局部缩小实际步长，并在接受子步末端执行节点增删。事件步长按 `safety * L_min / sqrt(EA / m_l)` 估算，默认 `safety=0.35`；细化窗口按当前放出缆长的轴向波传播时间计算，默认覆盖 50 次传播时间。可分别通过 `--payout-event-step-safety` 和 `--payout-event-wave-periods` 调整。该功能默认关闭，因此旧算例仍沿用原固定步长路线。

节点事件发生时，求解器会在事件前后重新刷新边属性、几何和包含附加质量的节点质量矩阵，并通过现有 `ForceAssembler` 与 `InternalModel` 重新装配当前外力和内力。事件诊断记录惯性质量、线动量、动能、弹性能、湿重势能及映射动力残差的前后变化；自由节点加速度随后按新拓扑下的装配力和质量重新计算。这里的加速度重算用于保持状态和输出一致，当前 IMEX 下一步仍由位置、速度和新装配力推进，不把事件诊断当作静力平衡约束。

`--payout-event-residual-smoothing` 可在事件后启用局部动力残差平滑，并会自动开启事件局部子步。稳定器只作用于导缆口后的前三个自由节点，先从映射加速度与力一致加速度之差中去掉质量加权平均分量，再生成合力为零的局部修正力；修正力按光滑权重衰减，不改变节点释放瞬间的位置、速度、参考长度和张力。`--payout-event-correction-periods` 设置持续时间相对于名义边轴向往返传播时间的倍数，默认 `2.0`。该功能默认关闭，输出会记录最大修正力、净修正力、累计修正冲量和修正功。

```powershell
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --topology payout-retrieval --payout-initial-first-edge-length 0.25 --payout-min-first-edge-length 0.10 --payout-speed 0.05 --line-length 2 --ds 0.5 --t-end 0.2 --dt 0.01 --history-interval 10 --output run_8a1_payout_retrieval
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --topology payout-retrieval --payout-initial-first-edge-length 0.20 --payout-min-first-edge-length 0.10 --payout-speed 0.05 --payout-speed-ramp 0 2 0 1 --line-length 3 --ds 0.5 --t-end 20 --dt 0.005 --history-interval 20 --output run_8a2_payout_cross_node
.\build-msvc\Release\dynamics_solver_run_case.exe --element-model der-axial --integrator imex-axial --topology payout-retrieval --payout-initial-first-edge-length 0.20 --payout-min-first-edge-length 0.25 --payout-speed 0.05 --payout-speed-ramp 0 2 0 1 --payout-event-substepping --payout-event-residual-smoothing --payout-event-correction-periods 2.0 --line-length 3 --ds 0.5 --t-end 12 --dt 0.005 --history-interval 1 --output run_8a3_event_substep
```

`--case-config` 读取嵌套 JSON 配置文件，先覆盖默认参数；后续同一次命令中的显式 CLI 参数再覆盖配置文件。7B-1 的代表性配置位于 `cases/7b_config_equivalence/`，覆盖基础来流、正弦拖点、平面海床摩擦、规则网格海床和 7A-3 时变外载荷。`--initial-geometry` 当前支持 `horizontal-x` 和 `vertical-down`，默认是 `horizontal-x`，因此旧算例行为不变。`--initial-tip-offset-x/y/z` 可给末端施加沿缆长线性分布的初始几何偏置，用于完全对称竖直接触工况的分支选择，不代表外部扰流。`--element-model` 当前支持 `centerline-lumped`、`der-axial` 和 `der-axial-bending`，`--integrator` 当前支持 `semi-implicit-euler` 和 `imex-axial`，`--compression` 当前支持 `tension-only` 和 `linear`。`--boundary` 当前支持 `fixed` 和 `prescribed-motion`；`--tow-motion` 当前支持 `fixed`、`constant-velocity`、`sinusoidal` 和 `csv`。`--tow-connection` 当前支持 `pinned` 和 `applied-bending-moment`；`--tow-moment-x/y/z` 会自动启用 `applied-bending-moment`。`--seabed-z` 启用平面海床，`--seabed-grid` 启用规则网格海床并优先于 `--seabed-z`，接触方向使用局部地形法向；`--contact-stiffness` 和 `--contact-damping` 设置法向罚函数接触参数。`--seabed-friction`、`--seabed-friction-coefficient`、`--seabed-static-friction-coefficient`、`--seabed-dynamic-friction-coefficient`、`--seabed-tangential-damping` 和 `--seabed-friction-regularization-velocity` 设置切向摩擦。`--nodal-force`、`--distributed-force` 和 `--spring-damper` 设置 7A-1 通用外载荷；`--nodal-force-ramp/sine`、`--distributed-force-ramp/sine` 和 `--spring-damper-ramp/sine` 设置 7A-3 时间变化外载荷。`--added-mass` 启用线体附加质量，`--ca-n` 和 `--ca-t` 设置法向/切向附加质量系数；附加质量进入节点有效惯性质量块，不作为 `ForceAssembler` 外力。`--ei` 设置弯曲刚度，默认 `0`。启用 `--history-interval` 时，历史文件会先写入 `t=0` 初始帧，然后再按步数间隔采样。

当前附加质量实现是 v1 范围：只覆盖线体中心线节点的平动惯性，即节点位置自由度 `x/y/z` 对应的 `3x3` 有效质量块。它没有引入截面姿态、角速度或扭转自由度，也没有实现转动附加惯量或流体力矩。若后续接入 `DerFull` / `CosseratRod`、夹持截面、拖体或附属物，需要为这些转动自由度或刚体自由度单独增加相应的结构转动惯量、转动附加惯量和流体力矩模型。

配置文件与命令行等价性检查：

```powershell
python scripts\compare_7b_config_cases.py
```

该脚本会分别用配置文件和等价命令行运行 5 个代表性算例，并生成 `../../outputs/7b_case_config_equivalence_report.md` 和 `../../outputs/7b_case_config_equivalence.csv`。

附加质量开关对比（在本目录构建 Release 版本后运行）：

```powershell
python scripts\compare_added_mass_cases.py
```

该脚本会对静水、定常来流、正弦拖点、时变外载荷和平面海床摩擦 5 个算例分别运行“关闭附加质量”和“开启附加质量”两组，并生成 `../../outputs/added_mass_comparison_report.md` 和 `../../outputs/added_mass_comparison.csv`。默认开启组使用 `--added-mass --ca-n 1.0 --ca-t 0.0`；可通过 `--ca-n` / `--ca-t` 覆盖。

输出文件：

```text
case.json            本次运行输入参数；6A/6B/6C 包含 seabed_enabled、seabed_kind、seabed_z、seabed_grid_path、contact_stiffness、contact_damping、摩擦参数、compression 和 initial_tip_offset；7A-1 包含 nodal_forces、distributed_forces 和 spring_dampers；7A-3 每条外载荷包含 time_function；8A 包含收放速度、第一边长度和事件局部子步参数
line.csv             最后时刻节点位置、速度、曲率；4B 还包含 bending_fx/y/z 和 bending_force；6A/6B/6C 包含 contact_fx/y/z、contact_force、contact_penetration、contact_normal_force、contact_friction_fx/y/z、contact_friction_force、contact_tangent_speed、contact_tangent_drive_force、contact_friction_utilization、contact_sticking 和 contact_slipping
edges.csv            最后时刻边长度、原长、张力、应变
summary.json         最后时刻摘要；4B 诊断包含 max_bending_force；附加质量诊断包含 max_node_added_mass；5B 连接诊断包含 tow_applied_moment、tow_recovered_moment、tow_moment_error 和 tow_equivalent_force_norm；6A/6B/6C 包含 contact_node_count、max_contact_penetration、max_contact_force、max_contact_normal_force、max_contact_friction_force、max_contact_tangent_speed、max_contact_tangent_drive_force、max_contact_friction_utilization、contact_stick_node_count 和 contact_slip_node_count；7A-2 包含 external_*_force_total_x/y/z 和 max_external_*_force；8A 包含 payout_deployed_length、payout_first_edge_rest_length、第一边边界标记、节点释放/回收累计次数、最近事件时刻、实际步长、事件前后质量/动量/能量/动力残差以及局部残差修正诊断
summary_history.csv  启用 --history-interval 时生成：time、max_tension、max_speed 等；4B 包含 max_bending_force；附加质量诊断包含 max_node_added_mass；5B 包含拖点连接弯矩诊断；6A/6B/6C 包含接触摘要诊断；7A-2 包含外载荷合力和最大节点外载荷诊断；8A 包含收放缆长度、第一边、actual_dt、局部细化状态、节点事件、事件质量/动量/能量/残差跳变量以及修正力/冲量/功
nodes_history.csv    启用 --history-interval 时生成：每个采样时刻的节点状态；4B 包含 bending_fx/y/z 和 bending_force；6A/6B/6C 包含接触和摩擦节点诊断
edges_history.csv    启用 --history-interval 时生成：每个采样时刻的边状态
```

直线单元收放缆（`PayoutRetrieval`）在 `nodes_history.csv` 和末态 `line.csv` 末列输出 `node_id`。历史表中的 `node` 从 0 起按当前帧缆口至末端排序，用于连接边；`node_id` 是同一次运行中求解器跟踪的网格节点标识。例如在缆口后插点，原节点可能从序号 1 变成 2，ID 不变。ID 不是材料质点标识，不能跨运行匹配。定长输出格式不变，旧文件缺列时不补造 ID。


### 释放应变率映射实验

`--payout-release-strain-rate-mapping` 启用移动分点速度映射，并自动开启事件局部子步；嵌套输入字段是 `topology.payout_retrieval.release_strain_rate_mapping_enabled`。默认 `false` 保留原线性映射。新选项补入分点比例随时间变化产生的速度，使第一/第二子边在释放瞬间继承父边几何应变率，不施加长度锁定，也不直接指定张力。

**仅修改速度映射仍是不完整的动力学实验**。2026-09-06 复核更正：旧集中质量统计混用了导缆口几何速度与自由节点材料速度，非零跳变量不能直接解释为物理冲量或注能。一致材料场积分下，共线兼容映射保持动量和动能；连续放缆仍需以下惯性、输运与步末受力求解的配套实现。

`summary.json` 和 `summary_history.csv` 新增三个单位为 `1/s` 的事件采样量：`topology_event_first_strain_rate_before`、`topology_event_first_strain_rate_after`、`topology_event_second_strain_rate_after`。它们记录最近一次事件映射前后值，不是后续每一帧的即时应变率；无事件时为零，需结合 `topology_event_count/time` 读取。仅在释放事件中，事件前第一边才是事件后第一/第二边共同的父边。`case.json` 新增 `payout_release_strain_rate_mapping_enabled`，既有输出字段不变。

运行 `python work/dynamics_solver_cpp/scripts/check_8a3_release_strain_rate_mapping.py`（仓库根目录），可对比线性映射、新映射、新映射加残差平滑，并检查 CLI/JSON 配置等价。它同时细化全局步长与事件步长。

### 材料输运放缆路线

启用材料输运和历史输出时，`summary_history.csv` 末尾追加 `material_initial_energy_J`、`material_energy_J`、`material_external_work_J`，分别为初始材料能量、当前材料能量和含入口输运在内的累计净外功。只有 `material_balance_available=1` 时可读；第 0 步尚未初始化，用首次有效记录的初始量作零时刻基准。能量包括材料动能、轴向储能和启用的 DER 弯曲储能。水惯性反力已进入功，不要再加水动能。未启用时不新增列；原有文件不迁移。见[三档核对](../../docs/testing.md#assessment-checks)。

`--payout-material-transport`（默认关闭）自动启用放缆拓扑、事件子步、兼容释放映射、结构一致质量和步末非线性轴向 IMEX。JSON 输入字段是 `topology.payout_retrieval.material_transport_enabled`。C++ 直接配置时还需显式设置 `PayoutRetrieval`、`DerAxial`、`ImexAxial` 和 `payout_event_substepping_enabled=true`；CLI/JSON 也仍需选择轴向单元与积分器。

独立对照开关为 `--consistent-mass` / `model.consistent_mass_enabled` 和 `--imex-axial-nonlinear` / `model.imex_axial_nonlinear_enabled`。材料输运开启时两者隐含生效，输出 `case.json` 记录有效状态。全部默认关闭，既有算例默认参数不变。

[F02 均匀流湿缆收放](cases/f02_uniform_current/README.md)已完成。规定速度下可在均匀网格上等张力拆边并按 `direct-2deg` 合边，附加水动量与动能按材料相对水速计算，结构材料收支按对地速度。[70 s 完整配置及复算](cases/f02_uniform_current/three-node-hold-cycle.md)演示放出三个节点、停缆、逆序收回和再次停缆。尚未验证长期多圈，不支持有流恒张力控制。

适用范围：均匀结构线密度、`DerAxial + EI=0 + ImexAxial`。8A-3 材料输运配置限于连续非负放缆；收缆和换向须显式启用下述 8A-4 双向模式。静水平床法向接触支持[无事件收放](cases/f08_normal_contact/README.md)和[缆端贴床、缆口一放一收](cases/f08_normal_contact/single-event-pair.md)，新增[单点粘着与缆口事件](cases/f08_normal_contact/single-stick-pair.md)，另支持[关闭湿缆事件的相邻双点粘滑](cases/f08_normal_contact/adjacent-stick-slip.md)，以及[远端两点粘着时的水中拆合](cases/f08_normal_contact/adjacent-stick-events.md)，不支持床面上重构、双点滑动时并用湿缆事件或更多材料点同时摩擦；速度跳变及事件残差平滑仍不支持。8C-1 允许静水中在固定长度一致质量或不跨节点材料输运时设置 `line.added_mass_enabled`、`Ca_n`、`Ca_t`；默认到达增删点事件会报错；静水直缆可显式开启 `topology.payout_retrieval.water_collinear_events_enabled`，支持[等张力拆边与可精确合并的直接回收](cases/8c2a_collinear_water/README.md)，不自动降级或截掉材料长度。[输入、数值和边界](cases/8c1_added_mass/README.md)。开启水中拓扑事件后，等张力放缆只拆首边，不要求相邻边共线。旧 `water_bent_release_enabled` 可省略，设为 false 也不禁用折角释放；严格共线策略仍拒绝折角回收；显式使用 `direct-2deg` 时才允许在 ≤2° 范围直接合边。[8C-2b 算例与对照](cases/8c2b_water_corner/README.md)。独立非线性选项要求 `DerAxial + EI=0 + ImexAxial`。迭代失败返回 `Failed`，恢复最后已接受的公共状态及诊断，并终止该求解器对象；不自动缩步重试，模块私有缓存不承诺回滚。

CLI 失败或未到 `t_end` 就耗尽 `max_steps` 时返回非零退出码，并在标准错误中输出原因。正常结果及失败时的部分结果均写入 `summary.json`：`run_status` 为 `completed/failed/incomplete`，`completed` 为布尔值，`run_message` 为原因；直接调用结果写出器保存未到终点的状态时为 `incomplete`。失败输出只包含最后已接受的状态，历史末帧也补写到该时刻，不能当成最终目标时刻的计算结果。

手填 `max_steps` 不得小于 `ceil(t_end/dt)`（整数附近容许浮点舍入）。这是最低步数，事件对齐、控制周期等可能增加实际步数。直线单元 CLI 对不足预算在初始帧停止，工作台在提交前拦截。省略或填 null 沿用自动预算。

直线单元在接受每步前检查节点、边及关键诊断量，包括向量模长溢出。若出现非有限值，`run_message` 标记试算步号、目标时刻、异常字段及适用时的节点或边索引（从 0 开始），回滚到上一次接受的状态并终止。数值有限不代表已收敛，失败前的帧仅供排查；不把异常数值置零后继续计算。

非线性 IMEX 的收敛判断不依赖绝对坐标原点；大坐标下最终存储的几何仍受双精度分辨率限制。事件细化窗口重叠时，每次释放/回收仍准确对齐事件时刻。CLI 自动预算包含事件截断步的余量，显式设置的 `--max-steps` 仍是硬上限。

新输出字段（`summary.json` / `summary_history.csv`）：

| 字段 | 含义 |
| --- | --- |
| `topology_event_material_momentum_jump` | 最近事件的材料动量跳变范数，N s；不含附加质量 |
| `topology_event_material_kinetic_energy_jump` | 最近事件的一致材料动能增量，J；保留正负号 |
| `material_balance_available` | 连续收支是否启用并已完成至少一步 |
| `material_momentum_balance_error` | 实际材料动量变化减去外力、约束反力和入口通量累计冲量的范数，N s |
| `material_energy_balance_error` | 材料动能与轴向弹性能变化减去相应累计功率积分，J；湿重作为外力功处理 |

旧 `topology_event_momentum_jump/kinetic_energy_jump` 保留历史混合速度/集总定义；不与新材料字段混用。事件字段是最近事件快照，非逐帧增量；无事件时为零。连续收支不可用时的默认零不是验收结果。固定步长误差与输出采样误差不等于物理注能。

**放缆拆边策略。** 输入键为 `topology.payout_retrieval.release_split_policy`：

- `equal-tension`（省略时的默认值）：两条子边继承父边应变。旧配置不需要改。
- `load-balanced`：须启用 `material_transport_enabled` 并满足上述材料输运限制。新节点切向微移，张力仍由轴向本构计算。只处理放缆单次拆边，不改变收缆行为。拼错值或缺少所需路线会明确报错，不自动切换求解器模型。

可直接运行[三次释放输入 case.json](cases/8a3_release_split/case.json)：

```powershell
work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe --case-config work/dynamics_solver_cpp/cases/8a3_release_split/case.json --output work/dynamics_solver_cpp/run_8a3_production_split/load_balanced
```

`summary.json` 和 `summary_history.csv` 的 `release_split_result`、`release_split_shift`（m）、`release_parent_tension/near_tension/far_tension`（公共前缀为 `release_`，单位 N）保存**最近一次释放瞬间**的结果。状态为 `none`、`equal-tension`、`already-balanced`、`load-balanced` 或带原因的 `fallback-*`；物理模型不支持与某次试移回退是两回事。瞬态张力应看 `edges_history.csv`。示例使用可选 `output.release_history_window_s: 0.1`，仅额外保存每次释放及之后 100 ms 内的全部接受步（同时保留初末帧）；默认 0，原 `history_interval` 行为不变。

### 双向速度与缆口恒张力

给定速度的[连续回收算例](cases/8a_retrieval_three_events/README.md)另提供合边诊断：`retrieval_near_tension`、`retrieval_far_tension` 是最近一次合边前两段的实际轴向张力，`retrieval_merged_tension` 是同刻新边张力（N）。与每帧 `fairlead_tension` 区分。可选 `output.retrieval_history_window_s` 与放缆窗口独立，默认 0；启用后记录回收时刻及窗口内全部接受步。

双向材料输运、只受拉时，可在 `topology.payout_retrieval` 设置 `"retrieval_merge_policy": "adaptive-arc"`。省略或设为 `"direct"` 仍按旧算法。自适应策略只对局部共面、允许移动材料分点的受拉区域重划。摘要中的 `last_retrieval_direct_extension`（m）是假想直接合边后的带符号伸长，`last_retrieval_merge` 给出最近一次实际选择：`local-arc`、`direct-no-risk` 或带回退原因的 `direct-*`。局部重划后首边可能覆盖不同材料范围，跨方案比较请用同一材料区间的平均张力。

在 `topology.payout_retrieval` 中二选一：

- **给定速度**：同时设置 `material_transport_enabled: true` 和 `bidirectional_transport_enabled: true`，用 `speed` 和可选的 `speed_time_function` 输入常值、连续斜坡或分段线性速度。正速度放缆，负速度收缆，零速度保持当前水中参考长度。速度表写成 `{"kind":"piecewise-linear","points":[[0,0],[1,1],[2,0],[3,0],[4,-1]]}`，每对数为 [时间 s，无量纲倍率]，乘 `speed` 后才是 m/s。至少两点，时间严格递增，表外保持最近端点倍率；要停车须明确给零。材料长度按分段梯形精确积分，并在折点和换向零点切步。旧输入不变，速度表不放宽拓扑保护。[完整往返工况与适用边界](cases/8c_straight_round_trip/full_cycle.md)。
- **反馈速度**：配置 `tension_control`，省略给定速度和速度函数；自动开启双向材料输运和事件子步。初次取初始第一边张力，以后每隔 `period` 秒取上一接受态张力。滤波后，张力高则倾向放缆，低则倾向收缆。PI 的积分可保留已有指令，死区不是强制速度清零。控制器限速、限加速度，并在长度限位前预留制动距离；受限时不再向饱和方向积分。它不规定自由末端受力，也不模拟恒扭矩电机。

| 控制参数 | 单位与含义 |
| --- | --- |
| `target`, `deadband` | N；第一边目标轴向张力、目标两侧的误差死区 |
| `kp`, `ki` | (m/s)/N、(m/s²)/N；比例与积分增益，至少一个为正 |
| `period`, `filter_time` | s；采样周期（默认 0.05）、一阶低通时间常数（0 表示不滤波） |
| `max_speed`, `max_acceleration` | m/s、m/s²；双向速度幅值和速度变化率的上限 |
| `min_length`, `max_length` | m；水中**参考总长**的范围，须覆盖初始水中长度 |

[2 N 水平直缆算例](cases/8a4_fairlead_tension/case.json)：固定缆口在左，右端用 40 N/m 弹簧连到初始末端位置；静水、无湿重。初始水中参考长度为 1.36 m（第一边 0.11 m，另外五边各 0.25 m）。缩短水中长度使缆及端部弹簧受拉。在 2 N 静力平衡时，缆伸长率为 2/200，弹簧伸长 2/40 m，故期望水中参考长度为 (1.36 − 2/40)/(1 + 2/200) = 1.29703 m。该计算只用于验证，不进入求解器。

```powershell
work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe --case-config work/dynamics_solver_cpp/cases/8a4_fairlead_tension/case.json --output work/dynamics_solver_cpp/run_8a4_fairlead_tension
```

`summary_history.csv` 中 `fairlead_tension` 是当前帧的实际首边张力；`control_sample_time/tension`（即 `control_sample_time`、`control_sample_tension`）及 `control_filtered_tension` 是最近一次控制采样。比较 `control_speed_command`（本周期末的指令速度）与 `payout_speed`（当前实际执行速度），可区分控制响应与机械瞬态。`control_integral` 是积分项对速度的贡献（m/s），`control_limited` 表示指令被限幅，不代表张力已达标。

节点历史中的 `vx/vy/vz` 仍是状态速度：导缆口节点为几何速度，其余自由节点为材料速度。因此入口材料速度不能直接从 node 0 的速度列读取，需按 `inletMaterialVelocity` 的定义计算；新材料动量/能量诊断已使用该定义。

复现：在仓库根目录运行 `python work/dynamics_solver_cpp/scripts/check_8a3_material_transport.py`。

## 放缆回归检查

- 规定运动的位移用于几何/刚度，速度增量用于本步惯性加速度，避免一致质量下将边界加速度错误减半；步末边界仍同步完整的解析运动学。
- 集中力和弹簧的 `node` 是初始节点编号，插入新节点后继续跟随同一节点，不是实时数组下标。`node=0` 仍是导缆口。输入格式不变；固定长度算例含义不变。回收有附件节点暂不支持，会明确报错并保留最后接受状态。
- `EA=0` 仍定位节点释放事件并守恒总参考长度；波速为零只关闭波传播时间细化，不关闭事件对齐。
- 默认 CTest 新增 `dynamics_solver_payout_review_motion/loads/events` 三项。运行 `ctest --test-dir build-msvc -C Release -R payout_review --output-on-failure` 可单独检查。

材料输运默认关闭。支持的组合及边界见[架构说明](../../docs/architecture.md)。

## 生成 3D 报告

生成通用三维结果报告：

```powershell
python ..\..\tools\dynamics_solver_report\render_report.py --input run_output --output run_output\report.html
python ..\..\tools\dynamics_solver_report\render_report.py --input run_4a_current_0p5_10s --output run_4a_current_0p5_10s\report.html
python ..\..\tools\dynamics_solver_report\render_report.py --input run_4a_current_horizontal_100s --output run_4a_current_horizontal_100s\report.html
```

报告包含：

```text
3D 线形查看和 z=0 海面参考面
瞬态历史滑块和播放/暂停控制，最终帧停留 3 秒
按 tension/strain 着色
张力、应变、曲率、速度、长度误差曲线
4B 输出存在弯曲力诊断列时显示 Bending Force 曲线
5B 输出存在拖点连接诊断时显示连接类型、输入弯矩、恢复弯矩和误差
6A/6B/6C 输出存在接触诊断时显示接触力曲线、接触节点、摩擦参数和海床平面或规则网格地形
基础 pass/fail 检查
静水解析张力 overlay
```

旧输出目录没有弯曲力列时仍可读取，报告会把弯曲力按 0 处理。

## DerAxial + ImexAxial

除 `CenterlineLumped + SemiImplicitEuler` 外，还提供 `DerAxial + ImexAxial` 主路径。4A 是纯轴向隐式，4B 通过 `DerAxialBendingModel` 加入显式 DER 弯曲力。

第一步范围只包括可拉伸轴向模型和轴向隐式推进：

```text
4A 打开：DER-compatible 节点/边状态、轴向应变、轴向张力、轴向刚度块、块三对角求解
4B 打开：`EI` 字段、DER 曲率二元组、显式弯曲内力
保留：ForceAssembler 外力路径、FixedPoint 边界、FixedLength 拓扑、现有报告输出协议
暂不打开：完整扭转、接触、收放缆、平台 6DOF、末端复杂拖体
```

核心时间步结构：

```text
几何更新 -> 显式柔项力 -> 轴向张力与轴向刚度块 -> 组装块三对角系统 -> Thomas 求解 -> 边界同步 -> 回算速度
```

张力不能来自静水解析公式。解析式只能用于测试或报告 overlay；求解器内部的张力应来自可拉伸轴向模型，例如 `T = EA * strain`，并可在 IMEX 隐式推进中输出对应的残差或诊断量。

建议第一版配置：

```text
element_model = DerAxial
integrator = ImexAxial
compression = TensionOnly
```

当前 4A 基础组件已加入：`DerAxialModel`、`ImexAxialIntegrator`、3x3 块三对角求解器，并已接入 `dynamics_solver_run_case` 的命令行选择入口。4B 新增 `DerAxialBendingModel`，弯曲力只作为显式柔项进入 RHS，隐式矩阵仍只装配轴向刚度块。运动拖点边界已作为 `PrescribedTowPointBoundary` 接入，固定拖点仍是默认行为；底层通过 `TowPointTrajectory::evaluate(t)` 统一查询拖点位置/速度/加速度，当前支持解析轨迹和 CSV 表格轨迹。IMEX 会把约束节点本步已知位移作为单位行右端参与求解，使第一条边的轴向隐式耦合能感知拖点运动。第四阶段专项测试覆盖静水、常量来流、集中质量路线对比、弯曲力有限差分和 4B 小 EI 算例，第一/二阶段算例回归测试也已加入。

验证要求：轴向隐式系统可解，张力输出可追溯，集中质量基准算例通过回归测试，报告工具能读取原有输出和带新增诊断字段的输出。

## 拖点连接条件与端部弯曲力矩

5B 当前不做平台 6DOF / 拖点力臂输入；平台输入后续可作为 5A 运动拖点边界的上层坐标转换。5B 的目标是把“拖点怎么动”和“拖点怎么传力/传矩”拆开：

```text
BoundaryConditionKind: FixedPoint / PrescribedMotion
TowConnectionKind:    Pinned / AppliedBendingMoment
```

`Pinned` 是默认连接，不额外施加弯矩。`AppliedBendingMoment` 第一版只支持 `DerAxialBending + ImexAxial`，把输入端部弯曲力矩投影到首段法向弯曲分量，并转换为节点 0/1 的等效力偶；`tow_moment_error` 表示恢复该有效弯曲分量的误差，不代表沿缆轴扭转分量已被表达。`CenterlineLumped` 和 `DerAxial` 请求端部弯曲力矩会在求解器创建期抛出配置错误，不会静默忽略。

5B 专项测试 `dynamics_solver_tow_connection_tests` 覆盖等效力偶的合力/合力矩、能力矩阵失败，以及 `DerAxialBending + AppliedBendingMoment` 算例可运行性。

## 当前限制

集中质量线不表示截面转动或扭转。拖点可使用给定位姿，求解器不反算平台运动。收放缆和接触的适用范围见[单元选型](../../docs/element-selection-guide.md)。
## 导缆口渐进网格

含附加质量的共线受拉回收可另外配置 `topology.payout_retrieval.water_retrieval_trial`，与是否采用渐进网格独立。不配置仍按原等伸长/材料速度规则。[完整湿缆往返与试算预算](cases/8c_fairlead_mesh/README.md#共线湿缆的试合边)。

同一配置位置可改选 `retrieval_merge_policy: "direct-2deg"`（不同时设置 `water_retrieval_trial`），按三维转角直接合边：≤2° 放行，>2° 拒绝。张力、动量、动能差记录但不作为拒绝条件；省略该策略时，原配置的行为不变。[湿重 1 N/m 往返结果](cases/8c_fairlead_mesh/README.md#按转角直接回收)。

收放缆配置可选 `topology.payout_retrieval.fairlead_mesh`；省略时网格和输出不变。[输入样例、局部拆合与验证边界](cases/8c_fairlead_mesh/README.md)。

## 分布载荷跟随哪一截缆？

`loads.distributed_forces[]` 可选 `reference`。省略或填 `"fairlead"`：`s0/s1` 始终从**当前缆口**沿参考弧长量，旧 JSON 和 CLI 保持原意。填 `"material"`：两个数从**初始缆口**量，之后载荷跟随这段材料。负材料坐标表示初始尚未放出的部分；只对当前已经部署的重叠长度施力。这不是按水面高度裁剪，也不是完整浮体模型。

例如 [T03 可运行工况](cases/t03_material_load/case.json) 中，6 m 缆初始 3–4 m 段承受向上 2 N/m。放出 1 m 后，材料绑定加载区变为距口 4–5 m；改成 `fairlead` 后仍为 3–4 m。两者全段在水中时都是 2 N。固定长度下两种定义相同，原有时间函数照常使用。
### 带弯曲 DER 的湿缆收放

`der-axial-bending` 支持规定速度的开阔水域动态往返。正弯曲刚度下，最近一次拆合的弯曲能前值、后值和有符号差值（J）单独写入历史和摘要；可设 `event_bending_energy_limit_j` 让超限事件回滚。[输入、实测和验证边界](cases/f02_uniform_current/der-bending-wet-cycle.md)

### 二次杆轴向应变选项

在二次杆 `case.json` 的 `model` 对象中可选填 `"axial_strain": "pointwise"`。省略或选 `"two-point-linear"` 保留原来的两点线性拟合。适用于 `quadratic-rod`、`quadratic-rod-bilinear`；不改变抗压比、弯曲模型或时间步。固定长度湿缆与给定初形的二次杆入口均接受此项；静水往返仍是专项驱动，不是通用湿缆收放入口。

固定材料长度时也可选 `"axial_strain": "linear-projection"`。每跨用五点积分拟合轴向应变的平均值和线性变化，再按原材料定律计算力和能量。投影不改中心线或弯曲模型。相邻跨独立拟合，内结点处 `sample` 取右跨值，最末端取左跨值。三种方法的冻结圆弧对照

`run_case` 的线性投影入口仍限固定长度湿缆及给定初形且 `speed=0` 的二次杆。[静水三放三收专项驱动](cases/f18_wet_pair/three.md#线性投影应变对照)可用 `--three-projection` 验证变长度湿缆；该选项不改通用配置默认值，也不保证拆跨时端点张力连续。

点值法在材料位置直接取中心线切向量的模减一作为应变，在同一材料定律下计算张力、储能和内力。保形插点前后，同一材料位置的应力应保持不变；沿跨积分仍使用数值积分，尤其在受拉与松弛交界处，并不保证逐位相等。删点会改变可表示的形状，不享有同样保证。[三放三收对照](cases/f18_wet_pair/three.md#点值轴向应变对照)
