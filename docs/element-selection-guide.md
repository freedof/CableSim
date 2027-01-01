# 拖曳缆动力学单元选型说明

按**要预测的物理量**选单元：只看整体走向和拖点张力，不一定需要抗弯；要算端部弯矩，就必须有抗弯能力；要区分同一单元左、右两处的轴力，还需要段内分布。单元阶次更高，不代表它能接入更多工程工况。

## 先按工况选

下表的“已验证”指仓库内有对应算例及结果，不等于实缆精度认证。“专项验证”指在专用入口或组件里做过试验；“不支持”指缺少相应物理或正式入口不接受该组合；“未验收”则不能理解为程序一定拒绝。

| 要解决的问题 | 优先选择 | 当前证据及边界 |
| --- | --- | --- |
| 固定长度，静水悬垂或定常流下看缆形和顶端张力 | `centerline-lumped` | 已验证基础工况；适合作为基线，不用来算抗弯反力。 |
| 轴向受力为主，规定速度放缆、停缆、回收 | `der-axial` | 已验证 0.3 m/s 均匀流、无海床的湿缆三节点往返，含水阻和一致附加质量。 |
| 固定长度，关注海床支承、沟槽跨越、局部弯曲或拖点端弯矩 | `der-axial-bending` | 有平床摩擦、网格坡面、端弯矩等算例。跨沟或尖脊处仍要检查缆网格是否能分辨地形。 |
| 要看一跨内部的缆形、张力梯度，或放缆插点前后的变化 | `quadratic-rod` | 正式湿缆入口限固定缆口、定长静水、无海床；静水湿缆往返有专项验证。 |
| 开阔水域，规定速度、非零抗弯刚度、连续跨节点收放 | `der-axial-bending` | 已验证等张力释放和不超过 2° 的直接回收；不含贴床或渐变网格。 |
| 一边收放，一边大范围贴床滑动 | 目前没有全面放行的选项 | 纯轴向线有受限的远端贴床验证，不能与弯曲收放验证拼成已验证的工程工况。 |
| 希望只受拉的松缆保住材料长度，并预测折叠位置、形态 | 目前没有通过该用途验收的选项 | 二次曲线能表示段内弯曲，但 1 m 微弯缆对照显示，改用二次单元并未阻止中心线大幅缩短。 |

## 四种单元怎么算

四种基础几何都有可选的拉压分段线性变体：在原输入名称后加 `-bilinear`，在 `model` 中显式给出 `compression_ratio`（抗压刚度除以抗拉刚度），不再同时指定旧的 `compression`。例如：

```json
{"model":{"element":"der-axial-bending-bilinear","integrator":"imex-axial","compression_ratio":0.1}}
```

拉长时仍用原来的 $EA$；压短时用 $rEA$。例如 $EA=1000$ N、$r=0.1$：拉长 1% 是 10 N 拉力，压短 1% 是 1 N 压力。$r=0$ 退化为只受拉，$r=1$ 为拉压等刚度；没有替所有线缆选定默认比例。这个参数**不改变几何、弯曲刚度或节点数，不是单元最小长度约束，也没有设置屈曲压力上限**。前三种仍是直边，二次杆仍在跨内分别求轴力。新变体输出的 `tension`（或 `tension_N`）只表示拉力；查看压力请看 `axial_force_N`，负值为压。微弯缆与自由端放缆对照

以下“张力”说的是沿缆轴线的力（N），不是截面的应力（Pa）。$EA$ 是轴向刚度，$EI$ 是弯曲刚度。对前三种直边，$L_0$ 是边的未伸长长度，$l$ 是当前端距；只受拉时，每条边的弹性张力都是：

$$
T = EA\max\!\left(0,\frac{l-L_0}{L_0}\right).
$$

这个式子说的是“拉长才产生弹性拉力”，不是“松弛后自动保长”。**集中质量或一致质量**决定质量如何进入运动方程；**只受拉或允许承压**决定材料怎样受力；两者都不决定单元几何是直线还是曲线。

### 1. 集中质量线：`centerline-lumped`

- **张力和弯曲：** 两节点之间是直边。典型配置把每段质量分给两端节点，按边长算一个张力，沿边方向拉住两端。许多直边可以连成下垂形状，也能由邻边转角输出几何曲率，但该模型**不产生弯曲恢复力**。
- **适合且已验证：** 固定长度、弯曲刚度可忽略，以湿重和流体阻力决定整体形状的基线算例。已有 5 m 静水和 0.5 m/s 定常流回归，检查顶端张力、末端运动及稳定状态。典型搭配为半隐式欧拉积分。[模型源码](../work/dynamics_solver_cpp/src/model/centerline_lumped_model.cpp) · [阶段回归](../work/dynamics_solver_cpp/tests/stage_regression_tests.cpp)
- **湿缆收放：** 同一直线单元可以显式指定 `model.mass_discretization` 为 `lumped` 或 `consistent`；沿用同一轴力公式，不新增单元类型。一致质量配 `imex-axial`，集中质量可以配同一 IMEX 或原半隐式 Euler。已对照 0.02 m/s 均匀流、30 s 停缆的全程。[配置、缆形和张力结果](../work/dynamics_solver_cpp/cases/f02_uniform_current/centerline-mass-cycle.md)。
- **不支持或不宜使用：** 不能用它计算端弯矩、护套抗弯反力或单边内部的张力梯度；本次湿缆往返不含海床、渐变网格、运动拖点或张力控制。

### 2. 纯轴向 DER：`der-axial`

- **张力和弯曲：** DER 指离散弹性杆，此处只启用轴向部分。几何和每边一个张力与第一种相同，**没有抗弯内力**。它原有的 IMEX 轴向刚度装配现在也供直线中心线单元复用；不是换了另一条张力公式。
- **适合且已验证：** 不需要预测弯矩时的拖曳与收放。F02 在均匀网格、规定速度、0.3 m/s 均匀流、无海床下，完成放三节点、停 30 s、收三节点、再停 30 s；使用等张力释放和不超过 2° 的直接回收。两档步长均恢复原材料节点序列及水中参考长度。[模型源码](../work/dynamics_solver_cpp/src/model/der_axial_model.cpp) · [F02 完整工况](../work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md)
- **受限支持：** F08 的静水平床验证包括远端单点粘着时缆口拆合、无跨点时相邻双点粘滑，以及远端双点均粘着时的一对拆合事件。**不支持**将这些结论外推到双点滑动时拆合、更多接触点铺床或在接触区删点。F02 的有流验证也不自动覆盖“有流 + 贴床 + 多事件”。[组合验证及正式限制 G01/G02](solver-verification-roadmap.md)

### 3. 带弯曲的 DER：`der-axial-bending`

- **张力和弯曲：** 单条边仍是直线，每边一个轴力。看连续三节点 A、B、C：当 AB 和 BC 在 B 处形成折角且 $EI>0$ 时，程序由离散曲率算出分配给三个节点的弯曲力。直观上它抵抗的是**两段之间打弯**，不是让 AB 本身变成一条曲线。常规 IMEX 路线轴向刚度隐式处理，弯曲力显式加入。[内力实现](../work/dynamics_solver_cpp/src/model/der_axial_bending_model.cpp)
- **适合且已验证：** 固定长度、抗弯会影响缆形或载荷的算例，例如[平床摩擦](../work/dynamics_solver_cpp/cases/7b_config_equivalence/flat_seabed_friction.json)、[网格坡面接触](../work/dynamics_solver_cpp/cases/7b_config_equivalence/grid_seabed_slope.json)、[时变端力与中部浮力](../work/dynamics_solver_cpp/cases/7b_config_equivalence/time_varying_load.json)。拖点施加端弯矩也有专门验证；T06 细网格在指定位置的曲率峰比简化梁理论高约 10.5%，不是实缆误差界。端弯矩对照
- **动态收放：** 已支持规定速度的开阔水域湿缆等张力释放及 ≤2° 直接回收，含真实 $EI>0$，并单独记录拆合的弯曲能跳量。[完整往返与复算](../work/dynamics_solver_cpp/cases/f02_uniform_current/der-bending-wet-cycle.md)。大折角合边、弯曲收放与海床接触或渐变网格的组合未放行；不以整缆储能或张力对齐代替局部曲率验收。[F09 与 G03 状态](solver-verification-roadmap.md)

### 4. 二次曲线杆：`quadratic-rod`

- **后续算例的张力选型：** 新建二次杆算例（含 `quadratic-rod-bilinear`）显式使用 `model.axial_strain: "pointwise"`。要算哪个材料位置的轴力，就用该位置的中心线伸长求应变；内力与拉伸储能也采用同一应变。保形插点前后，同一材料处的轴力连续，但不保证下一步没有振动。[静水三放三收对照](../work/dynamics_solver_cpp/cases/f18_wet_pair/three.md#点值轴向应变对照)
- **旧算例复现：** 不改旧配置与回归基线。省略该字段仍等价于 `"two-point-linear"`：每跨从两个内部点的伸长拟合一条应变直线。新旧方法对照时明确标记这组为旧方法。
- **线性投影：** `linear-projection` 将跨内应变投影成线性分布，与原两点拟合、逐点法是同一单元的不同应变算法。[静水往返专项对照](../work/dynamics_solver_cpp/cases/f18_wet_pair/three.md#线性投影应变对照)不代表已开放通用湿缆收放。
- **几何和弯曲：** 三种轴向选项共用切向连续的三维二次样条，均允许一跨内部弯曲。弯矩由中心线曲率和 $EI$ 得到，弯曲内力参与推进；不独立求解截面径向应力。[样条、轴力与弯曲实现](../work/dynamics_solver_cpp/src/model/quadratic_rod.cpp)
- **适合且已验证：** 在已覆盖的干净工况中研究段内分布、插点连续性和局部弯曲。专用 JSON 入口已验证三维无外载自由端放缆的单次释放；1 m 微弯缆靠拢用的是专门的两端约束验证程序。5.25 s 多次释放走完的是**允许承压的候选模型**，不能算作默认只受拉模型通过。F18 验证记录
- **固定长度湿缆：** 可接湿重、切向和法向水阻、方向一致附加质量，以及施加在物理末端的时变集中力。[3 m 静水卸载对照](../work/dynamics_solver_cpp/cases/f18_fixed_wet/README.md)用承压变体与带弯曲 DER 对比末端深度、同材料首跨平均张力；缆口点值另报。
- **当前边界：** 普通湿缆配置入口仍限固定缆口、固定长度、静水、无海床。独立验证程序已完成[静水一放一收](../work/dynamics_solver_cpp/cases/f18_wet_pair/README.md)和[一次三节点往返](../work/dynamics_solver_cpp/cases/f18_wet_pair/three.md)，不等于开放任意湿缆动态拆合、通用节点或分布载荷；真实松缆折叠仍未验收。[专用输入校验](../work/dynamics_solver_cpp/apps/run_case.cpp) · [F18 能力状态](solver-verification-roadmap.md)

## 怎样判断松缆算例是否选对了

不要只看末端坐标。**端点靠近**可以来自缆弯了，也可以来自计算出的中心线直接变短。现有 1 m 微弯缆算例中，右端靠近 100 mm 并保持 0.4 s；在相同的 8 段、0.05 ms、只受拉条件下，带弯曲 DER 的沿缆长度净缩短 **100.031 mm**，二次曲线杆净缩短 **100.246 mm**。两者都没有靠增加侧弯来容纳这段行程。若选型目标是再张紧时刻或松弛区形态，应同时核对**材料段弧长、端距、侧向挠度和端部反力**，不能把“计算跑完”当作通过。同工况对照与反力

**不另计为正式单元：** `QuadraticAxialSegment` 是固定直缆的一维轴向基函数验证件，并非三维曲线杆，也不是独立的 `run_case` 选项；`DerFull` 和 `CosseratRod` 是预留枚举。四种现有模型均不应作为完整截面扭转求解器使用。[一维验证件](../work/dynamics_solver_cpp/include/dynamics_solver/model/quadratic_axial_segment.h) · [单元枚举](../work/dynamics_solver_cpp/include/dynamics_solver/core/solver_case.h) · [项目理论推导](拖曳缆IMEX求解器推导.md)
