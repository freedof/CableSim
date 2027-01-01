# 拖曳缆 IMEX 求解器推导（面向代码实现）

日期：2026-06-23

> 本文把"拖曳柔体缆求解器"从**连续物理**一路推到**可执行算法**，按求解器搭建顺序组织：物理建模 → 离散 → 受力分析 → 方程整理 → 约束处理 → 时间推进（IMEX）→ 完整求解流程。目标是讲清数学/物理/算法，**不直接给代码**，但每一步都到"能照着写"的程度。
>
> **定位**：高保真缆求解器（预报形态 + 张力，对标 MoorDyn/OrcaFlex）。**时间推进主线 = IMEX**（隐式-显式分裂）。弹性用**可拉伸 DER**（保留 EA，能算张力）。约束用经典方法（拖点消元、接触罚函数），**不引入不可伸长约束、不引入 XPBD**（仅文末留可微/embodied 升级出口）。扭转作为完整 DER 框架的**扩展位**简要带过，主体推导聚焦拉伸 + 弯曲。

---

## 全文骨架

```text
一、物理对象建模  连续杆 → 三种变形 → 能量泛函与控制方程
二、离散          DER：顶点存位置、边存扭转，自由度与几何量
三、受力分析      节点受哪些力：弹性(拉/弯) + 水动力(Morison) + 重浮 + 边界 + 接触
四、方程整理      组装半离散运动方程 M ẍ = F(x, ẋ, t)，质量矩阵含附加质量
五、约束处理      拖点消元、接触罚函数、为什么不搞不可伸长约束
六、时间推进 IMEX 刚柔分裂 → 轴向隐式 + 其余显式 → 解三对角
七、完整求解流程  一个时间步从头到尾 + 初始化 + 对标验证 + 落地路线
```

---

# 一、物理对象建模

## 1.1 连续模型：细长弹性杆

拖曳缆是长细比极大（长度／直径可达 $10^3\sim10^4$）的细长柔性杆。物理上用 **Kirchhoff / Cosserat 弹性杆**理论描述：杆的构型由**中心线** $\mathbf x(s,t)$（$s$ 是沿杆的弧长参数）加上**材料标架**（描述截面绕轴的朝向）共同确定。

杆能发生三种变形，各对应一个刚度：

| 变形 | 几何度量 | 刚度 | 物理 |
|---|---|---|---|
| 拉伸 | 轴向应变 $\varepsilon=\partial_s\|\mathbf x\|-1$ | $EA$ | 缆被拉长 |
| 弯曲 | 曲率 $\kappa$ | $EI$ | 中心线弯曲 |
| 扭转 | 扭率 $\tau$ | $GJ$ | 截面绕轴扭转 |

其中 $E$ 是杨氏模量、$G$ 剪切模量、$A$ 截面积、$I$ 截面惯性矩、$J$ 极惯性矩。

## 1.2 能量泛函（变形的"势能"）

弹性杆的核心思想：**变形储存弹性势能，能量对构型求变分（导数）就是弹性力。** 连续形式：

$$
E_{\text{elastic}} = \underbrace{\int_0^L \tfrac12 EA\,\varepsilon^2\,ds}_{\text{stretch}} + \underbrace{\int_0^L \tfrac12 EI\,\kappa^2\,ds}_{\text{bend}} + \underbrace{\int_0^L \tfrac12 GJ\,\tau^2\,ds}_{\text{twist}}
$$

每一项都是"刚度 × 应变平方"的积分，与弹簧能 $\tfrac12 kx^2$ 同构——应变是"位移"、刚度是"劲度"。这个能量泛函是后面一切弹性力的来源。

## 1.3 状态变量与本文范围

完整状态 = 中心线 $\mathbf x(s,t)$（3 个分量）+ 扭转角 $\theta(s,t)$（1 个标量，描述截面绕轴转了多少）。

- **拉伸、弯曲只依赖中心线 $\mathbf x$**（边长、曲率都能从 $\mathbf x$ 算出）；
- **扭转需要额外的 $\theta$**（同一条弯曲的中心线，截面可绕轴转任意角，光看 $\mathbf x$ 看不出扭了多少）。

> **本文范围**：主体推导用**拉伸 + 弯曲**（只需中心线 $\mathbf x$）。扭转 $\theta$ 作为**扩展位**：在数据结构和能量框架里留好位置（边上存 $\theta$、留 $GJ$ 字段），但主体推导不展开，到第七部分标明"何处插入扭转"。理由：高保真缆在稳态高张力下扭转不主导，且扭转依赖 Bishop 标架（最易出错），适合作为后续扩展。

---

# 二、离散：DER

## 2.1 自由度挂在哪个几何实体

把连续中心线离散成 $N$ 个**顶点**的折线，顶点间是**边**。核心是"哪个量挂在顶点、哪个挂在边"：

```text
顶点(vertex) ●        边(edge) ──
   ●━━━━━━●━━━━━━●
 x_{i-1}  x_i   x_{i+1}
   └─e_{i-1}┘└──e_i──┘
```

| 变形 | 几何量 | 挂在哪 | 由几个点算 | 加自由度？ |
|---|---|---|---|---|
| 平动 | 位置 $\mathbf x_i$ | 顶点 | — | 3/顶点 |
| 拉伸 | 边长 $\lvert\mathbf e_i\rvert$ | 边 | 2 点 | 否（白嫖位置） |
| 弯曲 | 曲率 $(\kappa\mathbf b)_i$ | 顶点 | 3 点 | 否（白嫖位置） |
| 扭转 | 扭率 | 边（标量 $\theta_i$） | — | 是，1/边（扩展位） |

其中 $\mathbf e_i = \mathbf x_{i+1}-\mathbf x_i$ 是第 $i$ 条边的向量。

**关键洞察**：拉伸、弯曲都"白嫖"顶点位置——边长 $\lvert\mathbf e_i\rvert$、曲率都由顶点位置算出，**不增加自由度**。所以纯拉伸+弯曲的 DER 自由度就是 **3/顶点**（只有位置）。扭转才需要每条边额外存一个标量 $\theta_i$。

两个易错点：

1. **曲率必须三个顶点定义**：几何上两点定直线（无曲率）、三点定圆（有曲率）；微分上拉伸是一阶导（两点）、弯曲是二阶导（三点）。所以弯曲量挂在**顶点** $i$（用 $\mathbf x_{i-1},\mathbf x_i,\mathbf x_{i+1}$），不是挂在边。
2. **加拉伸能不增加自由度**：可拉伸 DER 仍是 3/顶点，因为边长完全由顶点位置算出。

## 2.2 关键几何量

后面要反复用到的离散几何量，先定义清楚：

- **边向量** $\mathbf e_i = \mathbf x_{i+1}-\mathbf x_i$，**边长** $\ell_i=\lvert\mathbf e_i\rvert$，**单位边方向** $\hat{\mathbf e}_i=\mathbf e_i/\ell_i$；
- **原长** $L_i^0$（边 $i$ 未变形时的长度）；
- **轴向应变** $\varepsilon_i = (\ell_i-L_i^0)/L_i^0$；
- **离散曲率（曲率二元组）**，挂在内部顶点 $i$：

$$
(\kappa\mathbf b)_i = \frac{2\,\mathbf e_{i-1}\times\mathbf e_i}{\lvert\mathbf e_{i-1}\rvert\lvert\mathbf e_i\rvert+\mathbf e_{i-1}\cdot\mathbf e_i}
$$

  分子叉乘衡量"两边多不共线"（弯得多厉害）、方向垂直弯曲平面；分母 $=\ell_{i-1}\ell_i(1+\cos\theta_{\text{bend}})$ 是归一化（$\theta_{\text{bend}}$ 为两边夹角），直时为零。用矢量而非标量夹角的原因：含弯曲方向、无奇异、对位置求导干净。

- **对偶长度** $\bar\ell_i = (\ell_{i-1}+\ell_i)/2$（顶点 $i$ 控制的"积分长度"，离散积分的 $ds$）。

---

# 三、受力分析：节点受哪些力

这一步把"连续能量泛函 + 外部环境"翻译成"每个节点 $i$ 受到的合力"。节点 $i$ 的受力清单：

$$
\mathbf F_i = \underbrace{\mathbf F_i^{\text{stretch}}+\mathbf F_i^{\text{bend}}}_{\text{elastic}} + \underbrace{\mathbf F_i^{\text{hydro}}}_{\text{hydro}} + \underbrace{\mathbf F_i^{\text{grav+buoy}}}_{\text{grav+buoy}} + \underbrace{\mathbf F_i^{\text{contact}}}_{\text{contact}} + \underbrace{\mathbf F_i^{\text{bc}}}_{\text{bc}}
$$

逐类推导。弹性力来自能量求导（§3.1–3.2），其余是外部环境力（§3.3–3.5）。

## 3.1 弹性力总原则：力 = 能量负梯度

不做逐个受力分析，而是**写能量、对位置求导**：

$$
\mathbf F_i^{\text{elastic}} = -\frac{\partial E_{\text{elastic}}}{\partial \mathbf x_i}
$$

离散能量（拉伸逐边、弯曲逐顶点）：

$$
E = \sum_i \frac{EA}{2L_i^0}(\ell_i-L_i^0)^2 + \sum_i \frac{EI}{2\bar\ell_i}\big\lvert(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0\big\rvert^2
$$

$(\kappa\mathbf b)_i^0$ 是自然曲率（直缆为 0）。**这个能量推导一次、符号求导得力公式一次**（或用自动微分），运行时只代数值——不是每步求导。

## 3.2 拉伸力（逐边，节点收 2 份）

边 $i$ 的拉伸能 $E_i^s=\frac{EA}{2L_i^0}(\ell_i-L_i^0)^2$。对它的两个端点求负梯度：

$$
\mathbf F_{i+1}^{(s,i)} = -\frac{\partial E_i^s}{\partial \mathbf x_{i+1}} = -\frac{EA}{L_i^0}(\ell_i-L_i^0)\,\hat{\mathbf e}_i = -T_i\,\hat{\mathbf e}_i,\qquad \mathbf F_i^{(s,i)} = +T_i\,\hat{\mathbf e}_i
$$

其中 **张力** $T_i = EA\,\varepsilon_i = \dfrac{EA}{L_i^0}(\ell_i-L_i^0)$。物理：边被拉长（$\ell_i>L_i^0$，$T_i>0$）则把两端点**沿边方向往里拉**。

节点 $i$ 同时是边 $i-1$ 的右端、边 $i$ 的左端，**收两条边的张力**：

$$
\mathbf F_i^{\text{stretch}} = T_{i-1}\,\hat{\mathbf e}_{i-1} - T_i\,\hat{\mathbf e}_i
$$

（方向：被左边一段往左拉、被右边一段往右拉。）

这是带宽 ±1（三对角）的来源，也是后面 IMEX 轴向隐式要处理的核心项。

## 3.3 弯曲力（逐顶点，节点收 3 份）

顶点 $i$ 的弯曲能 $E_i^b=\frac{EI}{2\bar\ell_i}\lvert(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0\rvert^2$，依赖 $\mathbf x_{i-1},\mathbf x_i,\mathbf x_{i+1}$ 三个顶点。链式求导：

$$
\frac{\partial E_i^b}{\partial \mathbf x_k} = \frac{EI}{\bar\ell_i}\big[(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0\big]\cdot\frac{\partial(\kappa\mathbf b)_i}{\partial \mathbf x_k},\qquad k\in\{i-1,i,i+1\}
$$

- 前因子 $\frac{EI}{\bar\ell_i}[(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0]$ = 广义弯矩（$\propto EI\times$曲率偏差）；
- 后因子 $\partial(\kappa\mathbf b)_i/\partial\mathbf x_k$ = 曲率对位置的几何导数（对叉乘/分母逐项求导，有解析式但繁）。**完整解析式见附录 A**（Bergou et al. 2008 的标准结果，可直接照写；不想手推也可用 autodiff 验证）。

**力的方向（"三指掰直"）**：弯曲项在三个顶点产生方向不同的力——中间节点的力沿曲率方向 $(\kappa\mathbf b)$（弯曲平面内、指向内凹侧），两侧节点反向。三力自平衡：

$$
\mathbf F_{i-1}^{(b,i)}+\mathbf F_i^{(b,i)}+\mathbf F_{i+1}^{(b,i)}=\mathbf 0
$$

（弯曲是内力，合力、合力矩为零，瞬态静态都成立——最强的 sanity check。）

**节点 $i$ 收 3 份弯曲力**：它出现在顶点 $i-1,i,i+1$ 三个弯曲项里，各得一份：

$$
\mathbf F_i^{\text{bend}} = -\frac{\partial E_{i-1}^b}{\partial\mathbf x_i}-\frac{\partial E_{i}^b}{\partial\mathbf x_i}-\frac{\partial E_{i+1}^b}{\partial\mathbf x_i}
$$

这牵扯 $\mathbf x_{i-2}\sim\mathbf x_{i+2}$ 五个顶点 → 带宽 ±2（五对角）。**弯曲在 IMEX 里放显式部分**（波速慢、不卡步长），所以不进隐式矩阵。

## 3.4 水动力（Morison 公式，展开）

缆在水中运动，水对它的作用力是**主导的外力**（拖曳缆的形态本质由"张力 vs 水阻力 vs 重浮力"三者平衡决定）。细长体的标准模型是 **Morison 公式**，按"相对速度 + 法向/切向分解 + 附加质量"组织。

### 3.4.1 相对速度与法向/切向分解

设节点 $i$ 处流体速度 $\mathbf u_i$（来流，可含洋流/平台尾流）、节点速度 $\dot{\mathbf x}_i$。**相对速度**：

$$
\mathbf u_i^{\text{rel}} = \mathbf u_i - \dot{\mathbf x}_i
$$

缆是细长体，水动力**强烈各向异性**——垂直缆轴（法向）的阻力远大于沿轴（切向）。所以要把相对速度按局部切向 $\hat{\mathbf t}_i$（≈ $\hat{\mathbf e}$ 方向）分解：

$$
\mathbf u^{\text{rel}}_{\parallel} = (\mathbf u^{\text{rel}}\cdot\hat{\mathbf t})\,\hat{\mathbf t}\quad(\text{tangential}),\qquad \mathbf u^{\text{rel}}_{\perp} = \mathbf u^{\text{rel}} - \mathbf u^{\text{rel}}_{\parallel}\quad(\text{normal})
$$

### 3.4.2 拖曳力（drag，速度平方项）

法向、切向各有一个拖曳系数，力 $\propto$ 相对速度平方（流体动压）：

$$
\mathbf F^{\text{drag}}_{\perp} = \tfrac12\rho_w\,C_{D\perp}\,D\,\ell\,\lvert\mathbf u^{\text{rel}}_{\perp}\rvert\,\mathbf u^{\text{rel}}_{\perp},\qquad
\mathbf F^{\text{drag}}_{\parallel} = \tfrac12\rho_w\,C_{D\parallel}\,\pi D\,\ell\,\lvert\mathbf u^{\text{rel}}_{\parallel}\rvert\,\mathbf u^{\text{rel}}_{\parallel}
$$

- $\rho_w$ 水密度、$D$ 缆直径、$\ell$ 该节点控制的缆长（≈对偶长度）；
- $C_{D\perp}\sim1.0\sim1.2$（法向，圆柱绕流）、$C_{D\parallel}\sim0.01\sim0.03$（切向，表皮摩擦，小得多）——这个巨大的各向异性正是缆"顺流飘"的原因；
- 用 $\lvert\mathbf u^{\text{rel}}\rvert\,\mathbf u^{\text{rel}}$（带模的形式）保证力的方向与相对速度一致、大小是平方。

### 3.4.3 附加质量与惯性力（加速度项）

缆加速时要带动周围一圈水一起加速，表现为**附加质量**。这一项很关键，因为它会进入**质量矩阵**（不是普通外力）：

$$
\mathbf F^{\text{added}} = -\rho_w\,C_a\,\forall\,\dot{\mathbf x}_{\perp,\text{rel-accel}}
$$

- $C_a$ 附加质量系数（圆柱法向 $\approx1.0$）、$\forall=\frac{\pi}{4}D^2\ell$ 排开水体积；
- **附加质量只在法向显著**（切向几乎无）；
- 工程实现：把法向附加质量 $m_a=\rho_w C_a\forall$ **加到节点的有效惯性质量上**（见 §4.2），而不是当外力——这样它自动进 $M\ddot{\mathbf x}$ 左边。完整 Morison 还有一个"流体加速度"项（Froude-Krylov），若来流定常可忽略。

### 3.4.4 小结

节点 $i$ 的水动力外力（进 $\mathbf F^{\text{hydro}}$）= 法向拖曳 + 切向拖曳（速度项）；附加质量（加速度项）则并入质量矩阵。**水动力是非线性的**（速度平方、依赖瞬时构型的切向），在 IMEX 里**放显式部分**（用旧速度算，简单）。

## 3.5 重力、浮力、接触、边界

- **重浮力（水中重量）**：$\mathbf F_i^{\text{grav+buoy}} = (\rho_{\text{cable}}-\rho_w)\,A\,\ell_i\,\mathbf g$，即"湿重"。注意密度差——浮力已抵掉一部分重力。这是常力，进显式部分。**这里用真实质量，绝不参与任何缩放。**
- **海底接触**：用罚函数——节点穿透海底（$z_i<z_{\text{seabed}}$）时加法向弹簧力 $\mathbf F^{\text{contact}}=k_c\max(0,z_{\text{seabed}}-z_i)\,\hat{\mathbf z}$（可加切向摩擦）。进显式部分。$k_c$ 取适中（太大引入新刚性）。
- **边界力**：拖点处平台通过缆施加的力。但实现上拖点用**直接消元**（§五），不显式算这个力——首节点位置直接给定，边界力被隐式包含。末端自由端无力（$T_N=0$），挂拖体则加拖体集中力。

---

（待续：四、方程整理　五、约束处理　六、IMEX 时间推进　七、完整求解流程）

# 四、方程整理：半离散运动方程

把受力分析的结果组装成"每个节点一个牛顿方程"，得到整个系统的**半离散运动方程**（空间已离散、时间还连续）。这是后面时间推进的对象。

## 4.1 系统运动方程

对每个节点 $i$ 写牛顿第二定律 $m\ddot{\mathbf x}=\sum\mathbf F$，堆叠所有节点成向量形式：

$$
\mathbf M\,\ddot{\mathbf x} = \mathbf F^{\text{stretch}}(\mathbf x) + \mathbf F^{\text{bend}}(\mathbf x) + \mathbf F^{\text{hydro}}(\mathbf x,\dot{\mathbf x}) + \mathbf F^{\text{grav+buoy}} + \mathbf F^{\text{contact}}(\mathbf x)
$$

- $\mathbf x\in\mathbb R^{3N}$ 是所有节点位置堆叠；
- $\mathbf M\in\mathbb R^{3N\times3N}$ 是质量矩阵（§4.2）；
- 右端各力项已在第三部分给出。

按"刚/柔"把右端力**预先分成两组**（这是 IMEX 的伏笔，§六会用到）：

$$
\mathbf M\ddot{\mathbf x} = \underbrace{\mathbf F^{\text{stretch}}(\mathbf x)}_{\text{stiff: axial}} + \underbrace{\mathbf F^{\text{bend}}+\mathbf F^{\text{hydro}}+\mathbf F^{\text{grav+buoy}}+\mathbf F^{\text{contact}}}_{\text{soft}}
$$

记作 $\mathbf M\ddot{\mathbf x} = \mathbf F^{\text{stiff}}(\mathbf x) + \mathbf F^{\text{soft}}(\mathbf x,\dot{\mathbf x})$。**只有拉伸（轴向 EA）是"刚"的**——它的波速 $c_a=\sqrt{EA/\rho A}\sim5000$ m/s，是 CFL 步长杀手；弯曲、水动力、重浮都"软"（波速低、不卡步长）。

## 4.2 质量矩阵（含附加质量）

节点 $i$ 的有效质量 = 缆自身质量 + 附加质量，且附加质量各向异性（只在法向）：

$$
m_i^{\text{struct}} = \rho_{\text{cable}}\,A\,\ell_i
$$

$$
\mathbf M_i = m_i^{\text{struct}}\,\mathbf I_3 + m_i^{a}\,(\mathbf I_3 - \hat{\mathbf t}_i\hat{\mathbf t}_i^\top)
$$

- $m_i^a=\rho_w C_a\forall_i$ 是法向附加质量；
- $(\mathbf I_3-\hat{\mathbf t}\hat{\mathbf t}^\top)$ 是**法向投影算子**（把附加质量只施加在垂直缆轴的方向）；
- 所以 $\mathbf M_i$ 是 $3\times3$ 块，**法向和切向质量不同**（法向多了附加质量）。整体 $\mathbf M$ 是块对角（每节点一个 $3\times3$ 块）。

> 实现注意：附加质量依赖瞬时切向 $\hat{\mathbf t}_i$，严格说 $\mathbf M$ 随构型变。工程上每步用当前 $\hat{\mathbf t}$ 更新即可（显式处理质量矩阵的方向）。

## 4.3 这个方程的特征（决定怎么解）

整理出方程后，看它的数值特征，这直接决定时间推进方式：

1. **非线性**：$\mathbf F^{\text{stretch}}$（$T=EA\varepsilon$、$\hat{\mathbf e}$ 都依赖 $\mathbf x$）、$\mathbf F^{\text{bend}}$（曲率非线性）、$\mathbf F^{\text{hydro}}$（速度平方）全非线性；
2. **刚性（stiff）**：$\mathbf F^{\text{stiff}}$ 的轴向刚度极大 → 系统含极快模态（轴向波）→ 显式被 CFL 卡死小步长；
3. **稀疏带状**：力只耦合相邻节点（拉伸 ±1、弯曲 ±2），雅可比是窄带状；
4. **柔的部分波速低**：弯曲、水动力、重浮不卡步长。

**核心矛盾**：刚性只来自轴向一项，却绑死整个系统的显式步长。这正是 **IMEX 的用武之地**——只把那一项（$\mathbf F^{\text{stiff}}$）隐式化，其余显式。这是第六部分的主线。

---

# 五、约束处理

约束 = 强制满足的硬条件，改变上面的运动方程。本项目（定位 A：高保真缆）只有两类必须处理的约束，且都用**经典轻量方法**，不引入重型约束求解器。

## 5.1 本项目约束清单与策略

| 约束 | 类型 | 处理方法 | 为什么这么选 |
|---|---|---|---|
| 拖点固定在平台 | 等式·非定常·边界 | **直接消元** | 最简、零负担、显式隐式都适用 |
| 海底不可穿透 | 不等式·接触 | **罚函数**（详见 §5.3） | 触底是少数节点偶发，罚函数够 |
| 不可伸长 | 等式·内部 | **不施加**（保留可拉伸） | 要算张力/张力波，且 IMEX 已消化轴向刚性 |

下面分别讲拖点消元（§5.2，必做）、海底接触罚函数（§5.3）、"为什么不搞不可伸长"（§5.4，关键决策）。

## 5.2 拖点边界：直接消元 + 张力反算

**思路**：首节点不是未知量，每步直接设成平台拖点的位置/速度/加速度——它从方程组里"消元"掉，只剩 $N-1$ 个内部节点要解。

### 5.2.1 拖点运动学（含力臂）

拖点固定在平台某点，随平台 6-DOF 运动。设平台位置 $\mathbf r_p(t)$、姿态旋转 $\mathbf R(t)$、角速度 $\boldsymbol\omega(t)$，拖点在平台体坐标系的位置 $\mathbf r_{\text{tow}}^{\text{body}}$：

$$
\mathbf x_0(t) = \mathbf r_p(t) + \mathbf R(t)\,\mathbf r_{\text{tow}}^{\text{body}}
$$

$$
\mathbf v_0(t) = \dot{\mathbf r}_p + \boldsymbol\omega\times(\mathbf R\,\mathbf r_{\text{tow}}^{\text{body}}),\qquad \mathbf a_0(t) = \ddot{\mathbf r}_p + \dot{\boldsymbol\omega}\times\mathbf r_{\text{arm}} + \boldsymbol\omega\times(\boldsymbol\omega\times\mathbf r_{\text{arm}})
$$

**必带 $\boldsymbol\omega\times\mathbf r$ 力臂项**——不能用平台质心轨迹近似拖点，否则机动工况边界就偏。

### 5.2.2 消元施加

```text
每个时间步：
  1. 内部节点 x_1..x_{N-1} 正常参与求解（IMEX 推进）
     —— 它们算第一条边张力 T_0 = EA(|x_1 - x_0| - L_0)/L_0 时，x_0 是已知值
  2. 首节点不解：x_0 = r_tow(t)，v_0 = v_tow(t)，a_0 = a_tow(t)   ← 三量一致设定
```

关键：**首节点从未知量里划掉**（$N-1$ 个真未知）；**内部节点照常受边界影响**（节点 1 的张力公式里 $\mathbf x_0$ 是已知定值——"缆挂在平台上"这个物理就这么自然实现，不需额外加边界力）。

### 5.2.3 张力反算（拖点载荷输出）

直接消元不直接给"平台拖缆的力"（被隐式吞掉）。要输出它（工程关心的载荷），反算：

$$
\mathbf F_{\text{tow}} = T_0\,\hat{\mathbf e}_0 \qquad\text{or}\qquad \mathbf F_{\text{tow}} = m_0\mathbf a_0 - \mathbf F_0^{\text{other}}
$$

稳态时它正好平衡整根缆的湿重+水阻力的合力。

### 5.2.4 两个坑（必须守）

1. **输入必须光滑**：平台轨迹若是离散采样，**直接差分**求 $\mathbf v_0,\mathbf a_0$ 会得到带噪声/突跳的值 → 假加速度从首节点灌进缆 → 激出**假张力波**污染全解。对策：先对平台轨迹做**样条插值**（至少 $C^2$ 连续），解析求导得速度/加速度，而非粗暴差分。真实强瞬态（急停）要靠自适应步长分辨，不是靠平滑抹掉。
2. **三量一致**：$\mathbf x_0,\mathbf v_0,\mathbf a_0$ 必须一起、一致地设（只设位置忘速度是常见 bug，会让边界处水动力算错）。

## 5.3 海底接触：罚函数处理

缆触底（深水段、卧底段）时不能穿透海床，这是**单边不等式约束** $g_i = z_i - z_{\text{seabed}}(x_i,y_i) \ge 0$（$g_i$ 是节点离海床的高度，$\ge0$ 表示在海床上方/面上）。严格做法是激活集/LCP，但本项目用**罚函数**——简单、轻量、和 IMEX 显式部分天然兼容。

### 5.3.1 法向罚力（核心）

只在**穿透时**（$g_i<0$）激活一个法向恢复力，把节点往海床面外推，力的大小正比于穿透深度（像一根只压不拉的单边弹簧）：

$$
\mathbf F_i^{\text{contact},\perp} = k_c\,\max(0,\,-g_i)\,\hat{\mathbf n}
$$

- $\hat{\mathbf n}$ = 海床法向（平海床即 $\hat{\mathbf z}$；起伏海床由 $z_{\text{seabed}}(x,y)$ 的梯度算）；
- $k_c$ = 接触刚度（罚参数）；
- $\max(0,-g_i)$ = 穿透深度，未穿透（$g_i\ge0$）时为零、力关闭。

> 可选增强：加阻尼项 $-c_c\,\dot g_i$（穿透速度）抑制触底回弹的振荡，即 $\mathbf F^{\text{contact},\perp}=[k_c\max(0,-g_i) - c_c\min(0,\dot g_i)]\hat{\mathbf n}$。

### 5.3.2 切向摩擦（按需）

卧底段缆与海床有摩擦（影响张力沿缆的传递、缆的滑移）。库仑摩擦模型：摩擦力反对切向滑移速度，上限是法向力的 $\mu$ 倍：

$$
\mathbf F_i^{\text{contact},\parallel} = -\min\!\big(\mu\,\lvert\mathbf F_i^{\text{contact},\perp}\rvert,\ c_t\lvert\mathbf v_i^{\parallel}\rvert\big)\,\hat{\mathbf v}_i^{\parallel}
$$

$\mathbf v_i^{\parallel}$ 是节点沿海床的切向速度、$\mu$ 摩擦系数。实现上常用"正则化库仑摩擦"（用 $\tanh$ 或线性段把静/动摩擦过渡平滑掉），避免速度过零时力突跳。demo 阶段可先不做摩擦，只做法向不穿透。

### 5.3.3 罚参数 $k_c$ 怎么选（关键，易踩坑）

罚函数的核心矛盾：**$k_c$ 太小则穿透明显（缆陷进海床）、太大则引入新刚性（接触波速 $\sqrt{k_c/m}$ 高 → 又卡 CFL 步长）**。取舍：

- 经验起点：让最大穿透深度控制在缆径量级以内（$k_c \sim$ 使 $k_c\cdot\delta_{\max}\approx$ 节点湿重量级，$\delta_{\max}$ 是可接受穿透）；
- $k_c$ 大到接触波速接近轴向波速时，会反过来变成步长瓶颈——这时要么调小 $k_c$ 容忍些穿透，要么把接触也放进 IMEX 隐式（一般不必，触底节点是少数）；
- 接触刚度的 CFL：$\Delta t < \sqrt{m_{\min}/k_c}$，选 $k_c$ 时验一下别让它比轴向 IMEX 放宽后的步长更紧。

### 5.3.4 在 IMEX 里放哪、流程

**接触力放显式部分**（进 $\mathbf F^{\text{soft}}$）——因为：① 触底是少数节点偶发，不值得进隐式三对角；② 接触非线性（单边、激活集随构型变），放隐式会破坏三对角结构。每步流程：

```text
每步（在算 F_soft 时）：
  for each node i:
      g = z[i] − z_seabed(x[i], y[i])          # 离海床高度
      if g < 0:                                 # 穿透才激活
          F_soft[i] += k_c·(−g)·n̂               # 法向罚力
          （按需）F_soft[i] += 切向摩擦
```

即接触作为一个**条件触发的外力**进显式装配，不改 IMEX 的隐式结构。

### 5.3.5 为什么不用更"硬"的方法

严格不可穿透（投影/LCP/乘子）能消除穿透，但：① 引入约束求解（破坏 IMEX 轻量性）；② 接触集随每步变化，乘子法要反复求解激活集，贵；③ 拖曳缆的触底通常是平缓接触（不是高速撞击），罚函数的微小穿透物理上可接受、且能被对标容忍。所以**罚函数是定位 A 下接触的合适选择**——和"不搞不可伸长约束"同一个哲学：保持求解器轻量，用最简够用的方法。

## 5.4 为什么不搞"不可伸长约束"（关键决策）

很多缆求解器把缆当"不可伸长"（$\ell_i\equiv L_0$，约束化）。**本项目（定位 A）刻意不这么做**，理由：

1. **要算张力分布和张力波**：不可伸长把张力从"$T=EA\varepsilon$ 算出来"变成"乘子 λ 解出来"——信息还在，但不如可拉伸直观，且张力波（横向 $c_t=\sqrt{T/\rho A}$）的精细刻画在可拉伸模型里更自然；
2. **IMEX 已经消化了轴向刚性**：不可伸长的动机是"EA 太大、显式扛不住"，但 IMEX 把轴向项隐式化后，**高 EA 不再是问题**——可拉伸 DER + IMEX 就能稳定大步长，不必把缆变成不可伸长；
3. **钢/芳纶缆应变本就小**：$\varepsilon=T/EA$ 很小，可拉伸模型的结果已经接近不可伸长，没必要强制 $\varepsilon=0$。

**结论**：保留可拉伸（每条边有真实 $\varepsilon$、真实 $T=EA\varepsilon$），让 IMEX 处理由此带来的轴向刚性。这就绕开了"需要乘子/KKT/XPBD 这类强约束求解器"的场景——**约束处理保持轻量（只有拖点消元 + 接触罚函数）**。

> 注：这正是定位 A 不需要 XPBD 的根本原因——XPBD 的核心卖点之一是"严格不可伸长 $\alpha=0$"，而我们刻意保留可拉伸，这个卖点用不上。

---

# 六、时间推进：IMEX

现在有了含约束的半离散方程 $\mathbf M\ddot{\mathbf x}=\mathbf F^{\text{stiff}}+\mathbf F^{\text{soft}}$（拖点已消元、首节点已知）。IMEX 负责把它**稳定地往前推一步**。

## 6.1 为什么 IMEX：只把"刚"的隐式化

回顾 §4.3 的核心矛盾：**刚性只来自轴向拉伸一项**，却绑死整个显式步长。三种朴素选择都不理想：

- 全显式：被轴向 CFL 卡死（$\Delta t\sim0.2$ms）；
- 全隐式：每步解整个非线性系统（含弯曲五对角 + 水动力非线性 + 牛顿迭代），贵且 GPU 不友好；
- 质量缩放：压低轴向波速，但会**失真**（强瞬态张力波被抹平）——定位 A 要高保真，不接受。

**IMEX 的折中**：把唯一的刚项（轴向拉伸）用**新位置**算（隐式），其余全用**旧位置/旧速度**算（显式）。这样：

- 轴向刚性被隐式吸收 → 步长不再受轴向 CFL 限制；
- 只需解一个**三对角**系统（只含轴向耦合）→ 比全隐式便宜得多；
- 轴向波被**正确求解**（不像质量缩放那样改慢）→ 高保真。

## 6.2 半隐式时间离散

用二阶中心差分离散加速度，**刚项取新位置 $\mathbf x^{n+1}$、柔项取旧值**：

$$
\mathbf M\,\frac{\mathbf x^{n+1}-2\mathbf x^n+\mathbf x^{n-1}}{\Delta t^2} = \mathbf F^{\text{stiff}}(\mathbf x^{n+1}) + \mathbf F^{\text{soft}}(\mathbf x^n,\dot{\mathbf x}^n)
$$

（也可用速度形式/广义-α，这里用最直观的形式说明结构。）问题：$\mathbf F^{\text{stiff}}(\mathbf x^{n+1})$ 含未知 $\mathbf x^{n+1}$，且非线性（$T=EA\varepsilon$、$\hat{\mathbf e}$ 都依赖 $\mathbf x^{n+1}$）。

## 6.3 轴向项线性化（半隐式的关键一步）

严格解 $\mathbf F^{\text{stiff}}(\mathbf x^{n+1})=0$ 要牛顿迭代。工程上常用**线性化半隐式**：把轴向力在当前构型 $\mathbf x^n$ 处线性化（一阶 Taylor）：

$$
\mathbf F^{\text{stiff}}(\mathbf x^{n+1}) \approx \mathbf F^{\text{stiff}}(\mathbf x^n) + \mathbf K_a^n\,(\mathbf x^{n+1}-\mathbf x^n)
$$

其中 $\mathbf K_a^n = \partial\mathbf F^{\text{stiff}}/\partial\mathbf x\big|_{\mathbf x^n}$ 是**轴向刚度矩阵**（只含轴向项，三对角块）。轴向刚度的主部：沿边方向的刚度 $EA/L_0$，对边 $i$ 贡献一个 $3\times3$ 块 $\frac{EA}{L_0}\hat{\mathbf e}_i\hat{\mathbf e}_i^\top$（投影到边方向），撒到相邻两节点 → 三对角。

代入离散方程，整理成关于 $\Delta\mathbf x=\mathbf x^{n+1}-\mathbf x^n$ 的**线性系统**：

$$
\Big(\frac{\mathbf M}{\Delta t^2} - \mathbf K_a^n\Big)\,\Delta\mathbf x = \mathbf F^{\text{stiff}}(\mathbf x^n) + \mathbf F^{\text{soft}}(\mathbf x^n,\dot{\mathbf x}^n) + \frac{\mathbf M}{\Delta t^2}(\mathbf x^n-\mathbf x^{n-1})
$$

左端矩阵 $\mathbf A = \mathbf M/\Delta t^2 - \mathbf K_a^n$ 是**对称三对角块**（$\mathbf M$ 对角 + $\mathbf K_a$ 三对角），右端 $\mathbf b$ 是已知的力。

## 6.4 解三对角系统

$\mathbf A\,\Delta\mathbf x=\mathbf b$ 中 $\mathbf A$ 是三对角块（每块 $3\times3$）。用 **块 Thomas 算法**（三对角追赶法）$O(N)$ 求解：

```text
前向消元：逐节点消去下对角，得上三角
回代：    从末节点反推 Δx
```

每步只解一次（线性化半隐式）或几次（若做牛顿迭代）。这是 IMEX 比全隐式便宜的核心——只解三对角、不解满带状、不组装弯曲 Hessian。

## 6.5 单步推进总结

```text
一个 IMEX 时间步（已知 x^n, x^{n-1}, v^n）：
  1. 更新几何：e_i, ℓ_i, ê_i, 曲率, 切向 t̂_i
  2. 算柔项力 F_soft(x^n, v^n)：弯曲 + Morison水动力 + 重浮 + 接触
  3. 算刚项力 F_stiff(x^n)：轴向张力；并组装轴向刚度 K_a^n（三对角）
  4. 组装 A = M/Δt² − K_a^n（三对角块），b = F_stiff + F_soft + M/Δt²(x^n − x^{n-1})
  5. 块 Thomas 解 A·Δx = b  →  x^{n+1} = x^n + Δx
  6. 拖点边界：x^{n+1}[0] = r_tow(t^{n+1})（消元，每步覆盖）
  7. 更新速度：v^{n+1} = (x^{n+1} − x^n)/Δt
```

## 6.6 步长怎么定

IMEX 步长不再受轴向 CFL 限制，由**剩下的柔项**和**精度**决定：

- 稳定性：受弯曲波、水动力的较宽 CFL 限制（远松于轴向）；
- 精度：要能分辨你关心的物理（横向张力波 $c_t/2L$、平台机动频率）；
- 实践：从一个试探步长开始，对标解析解/MoorDyn 调整；强瞬态段可自适应收小。


---

# 七、完整求解流程

把前面所有部分串成一个能照着写代码的完整流程。

## 7.1 数据结构（按完整 DER 框架，扭转留扩展位）

```text
顶点 i：
    x[i]         位置 (3)              ← 主自由度
    v[i]         速度 (3)
    m_struct[i]  结构质量
    m_added[i]   法向附加质量
边 i：
    L0[i]        原长
    EA[i], EI[i] 拉伸/弯曲刚度
    GJ[i]        扭转刚度            ← 扩展位（暂不参与求解）
    theta[i]     扭转角              ← 扩展位（暂不更新）
全局：
    平台轨迹 r_p(t), R(t), ω(t)  →  样条插值，可解析求 v_tow, a_tow
    流场 u(x,t)、海底高程 z_seabed(x,y)
```

扭转字段（GJ、theta）先建好但不激活——这样将来加扭转是"填空"而非"重构"。

## 7.2 主循环（IMEX 完整流程）

```text
初始化：
    初始线形 = 稳态解（见 7.3）；v = 0；x_prev = x
    选 Δt（见 6.6）

for each time step n:
    ── 几何更新 ──
    算 e_i, ℓ_i, ê_i, 切向 t̂_i, 曲率 (κb)_i
    算有效质量矩阵 M_i = m_struct·I + m_added·(I − t̂t̂ᵀ)

    ── 力（刚柔分组）──
    F_stiff = 轴向张力 T_i = EA·ε_i，撒给相邻节点（沿 ê）
    F_soft  = 弯曲力（能量求导，3 份/节点）
            + Morison 水动力（法向/切向拖曳，用 v^n）
            + 重浮力（湿重）
            + 海底接触罚力（穿透时）

    ── 组装并解三对角 ──
    K_a = 轴向刚度（Σ_edge EA/L0·êêᵀ，三对角块）
    A = M/Δt² − K_a
    b = F_stiff + F_soft + M/Δt²·(x − x_prev)
    块 Thomas 解 A·Δx = b
    x_new = x + Δx

    ── 边界（消元）──
    x_new[0] = r_tow(t^{n+1})    （v_0, a_0 一致设定）

    ── 速度与推进 ──
    v = (x_new − x)/Δt
    x_prev = x;  x = x_new

    ── 输出（按需）──
    张力分布 T_i；拖点载荷 F_tow = T_0·ê_0
```

## 7.3 初始化：稳态解当初值

别从直线冷启动（会激出巨大初始瞬态）。先求一个**稳态拖曳线形**当 $t=0$ 初值：

- 方法：**动态松弛**——用大阻尼跑 IMEX（或显式）直到 $\dot{\mathbf x}\to0$，得到 $\mathbf F=0$ 的稳态平衡线形；
- 或：直接解静态平衡 $\mathbf F^{\text{stiff}}(\mathbf x)+\mathbf F^{\text{soft}}(\mathbf x,0)=0$（牛顿-拉夫森，无速度项）。

稳态线形物理上是"张力 + 湿重 + 水阻"三力平衡的悬链状曲线。

## 7.4 对标验证（高保真的硬考核）

定位 A 是高保真，必须对标——这是"算得对不对"的客观标准：

| 算例 | 对标对象 | 检验什么 |
|---|---|---|
| 单根稳态悬垂 | 解析悬链线（无水流时） | 线形、张力分布 |
| 稳态拖曳 | MoorDyn | 形态、顶端张力 |
| 阶跃来流/机动 | OrcaFlex（隐式商软） | 瞬态张力波、动态响应 |

验收级精度（每 100m 形态误差 ≤2m、张力误差在百分位级）必须靠对标确认，不能只看"跑得稳"。

## 7.5 分阶段落地路线

| 阶段 | 内容 | 时间积分 | 验证 |
|---|---|---|---|
| **v1** | 单根、拉伸+弯曲、拖点消元、Morison | IMEX（线性化半隐式）+ 块 Thomas | 对上解析悬链线 / MoorDyn 稳态 |
| **v2** | + 平台 6DOF 机动、输入平滑、自适应步长、海底接触 | IMEX + 瞬态自适应 | 对上 OrcaFlex 瞬态 |
| **v3（扩展）** | + 扭转（激活 GJ/θ/Bishop 标架）、hockling 预报 | IMEX，扭转项处理见 7.6 | hockling 算例 |

**v1 最小闭环很小**：几何更新 + 轴向张力 + 弯曲力 + Morison + 拖点消元 + 块 Thomas，就能跑出稳态线形对标。先把这个做出来，再加机动、接触、扭转。

## 7.6 扭转扩展位（何处插入）

主体推导用拉伸+弯曲（只需中心线 $\mathbf x$）。将来加扭转时，在以下位置"填空"：

- **状态**：激活边上的 $\theta_i$ 自由度（系统自由度从 $3N$ 变 $3N+E$）；
- **能量/力**：加扭转能 $\sum\frac{GJ}{2\bar\ell}(m_i-m_i^0)^2$（$m_i$ 是离散扭率，依赖 Bishop 参考标架）；力 = 对 $\theta$ 求导（扭矩）+ 对位置求导（弯-扭耦合力）；
- **标架更新**：每步用 Bishop 平行传输更新参考标架（最易错，单独验证）；
- **IMEX 里**：扭转刚度 GJ 通常远小于 EA，扭转波速不主导 → **扭转项可放显式部分**（柔），不必进隐式三对角。这是好消息：加扭转不改 IMEX 的隐式结构，只在 $\mathbf F^{\text{soft}}$ 里多一项 + 多一组 $\theta$ 的演化方程。

## 7.7 未来升级出口：可微 / XPBD（不在本版范围）

本版是高保真缆求解器，IMEX 为唯一主线，**不含 XPBD**。但若将来要接 **embodied 可微仿真**（机器人线缆操作、可微轨迹优化、用求解器做控制/辨识），需要求解器**可微**——那时可考虑把求解范式换成 **XPBD**（投影迭代天然易做成可微），或对 IMEX 做隐式微分（through 三对角求解反传）。这是战略层面的升级，与当前"高保真预报"目标正交，留作出口、不在本文展开。

---

# 八、一页纸总结

```text
物理：细长弹性杆，三种变形(拉/弯/扭)储弹性能，能量求导 = 弹性力
离散：DER，顶点存位置(3/点)，边存扭转(扩展位)；拉伸/弯曲白嫖位置
受力：弹性(拉伸沿边±2份/弯曲跨3顶点±3份) + Morison水动力(法向阻力主导)
      + 湿重 + 海底罚力 + 拖点边界
方程：M ẍ = F_stiff(轴向,刚) + F_soft(弯曲/水动力/重浮/接触,柔)
      M 含法向附加质量；刚性只来自轴向 EA
约束：拖点直接消元(+张力反算)；海底罚函数；不搞不可伸长(保留可拉伸)
推进：IMEX —— 轴向隐式(线性化→三对角→块Thomas) + 其余显式
      躲开轴向CFL、轴向波保真、单步只解三对角
流程：稳态解初始化 → 每步(几何→刚柔分力→组装A,b→Thomas→消元→更新v)
      → 对标悬链线/MoorDyn/OrcaFlex
扩展：扭转(放显式,不改隐式结构) / 可微XPBD(接embodied,未来出口)
```

**v1 先做这个最小闭环**：几何 + 轴向张力 + 弯曲力 + Morison + 拖点消元 + 块 Thomas → 稳态线形对标解析悬链线。跑通了再加机动、接触、扭转。

---

# 附录 A · 关键解析公式（可直接照写）

这一节把正文里"较繁、常被指向论文"的解析式直接写出来，主要是 **DER 弯曲项的曲率二元组及其梯度**（Bergou, Wardetzky, Robbins, Audoly, Grinspun, *Discrete Elastic Rods*, SIGGRAPH 2008，及 2010 扩展）。照这些式子就能写出弯曲力，不必再翻论文。

## A.1 曲率二元组（curvature binormal）

内部顶点 $i$，相邻两边 $\mathbf e_{i-1}=\mathbf x_i-\mathbf x_{i-1}$、$\mathbf e_i=\mathbf x_{i+1}-\mathbf x_i$：

$$
(\kappa\mathbf b)_i = \frac{2\,\mathbf e_{i-1}\times\mathbf e_i}{\lvert\mathbf e_{i-1}\rvert\lvert\mathbf e_i\rvert+\mathbf e_{i-1}\cdot\mathbf e_i}
$$

记分母 $\chi_i = \lvert\mathbf e_{i-1}\rvert\lvert\mathbf e_i\rvert+\mathbf e_{i-1}\cdot\mathbf e_i$（恒正，除非两边反向 180°，物理上不出现）。

## A.2 曲率二元组对位置的梯度

$(\kappa\mathbf b)_i$ 依赖 $\mathbf x_{i-1},\mathbf x_i,\mathbf x_{i+1}$，对三者各有一个 $3\times3$ 梯度矩阵（Jacobian）。先定义反对称叉乘矩阵 $[\mathbf a]_\times$（满足 $[\mathbf a]_\times\mathbf b=\mathbf a\times\mathbf b$）：

$$
[\mathbf a]_\times = \begin{bmatrix} 0 & -a_z & a_y \\ a_z & 0 & -a_x \\ -a_y & a_x & 0 \end{bmatrix}
$$

则三个 Jacobian 为（$\otimes$ 是外积，$\mathbf a\otimes\mathbf b=\mathbf a\mathbf b^\top$）：

$$
\frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_{i-1}} = \frac{-2[\mathbf e_i]_\times - (\kappa\mathbf b)_i\otimes\nabla_{i-1}\chi_i}{\chi_i}
$$

$$
\frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_{i+1}} = \frac{-2[\mathbf e_{i-1}]_\times - (\kappa\mathbf b)_i\otimes\nabla_{i+1}\chi_i}{\chi_i}
$$

$$
\frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_{i}} = -\frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_{i-1}} - \frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_{i+1}}
$$

最后一行**不是巧合**：$(\kappa\mathbf b)_i$ 在三顶点同时平移下不变（刚体平移不改曲率），故三个 Jacobian 之和为零——这也是验证你梯度写对没有的 sanity check。

其中分母梯度 $\nabla\chi_i$（$\chi_i=\lvert\mathbf e_{i-1}\rvert\lvert\mathbf e_i\rvert+\mathbf e_{i-1}\cdot\mathbf e_i$）：

$$
\nabla_{i-1}\chi_i = -\Big(\frac{\lvert\mathbf e_i\rvert}{\lvert\mathbf e_{i-1}\rvert}\mathbf e_{i-1} + \mathbf e_i\Big),\qquad \nabla_{i+1}\chi_i = \frac{\lvert\mathbf e_{i-1}\rvert}{\lvert\mathbf e_i\rvert}\mathbf e_i + \mathbf e_{i-1}
$$

（推导：$\partial\lvert\mathbf e\rvert/\partial\mathbf x=\pm\hat{\mathbf e}$、$\partial(\mathbf e_{i-1}\cdot\mathbf e_i)/\partial\mathbf x$ 用乘积法则，逐项组合即得。）

## A.3 弯曲力（组装）

有了上面的 Jacobian，弯曲力就是正文 §3.3 的链式式代入。顶点 $i$ 的弯曲能 $E_i^b=\frac{EI}{2\bar\ell_i}\lvert(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0\rvert^2$，它施加在节点 $k\in\{i-1,i,i+1\}$ 的力：

$$
\mathbf F_k^{(b,i)} = -\frac{\partial E_i^b}{\partial\mathbf x_k} = -\frac{EI}{\bar\ell_i}\Big(\frac{\partial(\kappa\mathbf b)_i}{\partial\mathbf x_k}\Big)^\top\big[(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0\big]
$$

注意是 Jacobian 的**转置**乘以"广义弯矩"向量 $[(\kappa\mathbf b)_i-(\kappa\mathbf b)_i^0]$（$3\times3$ 转置 × $3\times1$ = $3\times1$ 力）。

节点 $i$ 的总弯曲力 = 它参与的三个弯曲项（顶点 $i-1,i,i+1$）各撒一份之和（正文 §3.3）。

**实现校验**：① 单个弯曲项的三份力之和应为零（$\sum_k\mathbf F_k^{(b,i)}=\mathbf 0$，内力自平衡）；② 用有限差分 $\partial E/\partial\mathbf x\approx[E(\mathbf x+\epsilon)-E(\mathbf x-\epsilon)]/2\epsilon$ 数值验证解析梯度（写 DER 必做的一步）。

## A.4 拉伸力与轴向刚度（IMEX 隐式块用）

拉伸是一阶量，解析式简单、直接给全。边 $i$，$\mathbf e_i=\mathbf x_{i+1}-\mathbf x_i$、$\ell_i=\lvert\mathbf e_i\rvert$、$\hat{\mathbf e}_i=\mathbf e_i/\ell_i$、张力 $T_i=\frac{EA}{L_i^0}(\ell_i-L_i^0)$。

**力**（节点 $i$ 与 $i+1$ 受边 $i$ 的拉伸力）：

$$
\mathbf F_{i+1}^{(s,i)} = -T_i\,\hat{\mathbf e}_i,\qquad \mathbf F_i^{(s,i)} = +T_i\,\hat{\mathbf e}_i
$$

**轴向刚度块**（IMEX 隐式三对角要用，$\mathbf K_a=\partial\mathbf F^{\text{stretch}}/\partial\mathbf x$）。边 $i$ 对其两端点的 $3\times3$ 刚度块：

$$
\frac{\partial\mathbf F_{i+1}^{(s,i)}}{\partial\mathbf x_{i+1}} = -\Big[\underbrace{\frac{EA}{L_i^0}\,\hat{\mathbf e}_i\otimes\hat{\mathbf e}_i}_{\text{material, axial}} + \underbrace{\frac{T_i}{\ell_i}\,(\mathbf I_3-\hat{\mathbf e}_i\otimes\hat{\mathbf e}_i)}_{\text{geometric, transverse}}\Big]
$$

两部分的物理意义：

- **材料刚度** $\frac{EA}{L_0}\hat{\mathbf e}\otimes\hat{\mathbf e}$：沿边方向的拉伸劲度（投影到 $\hat{\mathbf e}$），这是**主部**，IMEX 隐式块的核心；
- **几何刚度** $\frac{T}{\ell}(\mathbf I-\hat{\mathbf e}\otimes\hat{\mathbf e})$：张力下横向扰动的恢复（绷紧的弦横向也有劲度，这正是横向张力波 $c_t=\sqrt{T/\rho A}$ 的来源）。

工程上 IMEX 隐式块可**只取材料刚度**（主部、保证轴向稳定），几何刚度小、可放显式或忽略——这让三对角组装更简单。撒到全局：边 $i$ 贡献 4 个 $3\times3$ 块到 $\mathbf K_a[i,i],\mathbf K_a[i,i{+}1],\mathbf K_a[i{+}1,i],\mathbf K_a[i{+}1,i{+}1]$，整体三对角。

## A.5 块三对角求解（块 Thomas）

IMEX 要解 $\mathbf A\,\Delta\mathbf x=\mathbf b$，$\mathbf A$ 是 $N$ 个 $3\times3$ 块组成的三对角阵（块下、对、上对角记 $\mathbf a_i,\mathbf b_i,\mathbf c_i$）。块 Thomas：

```text
前向消元：
  C'_1 = b_1^{-1} c_1 ;  d'_1 = b_1^{-1} d_1
  for i = 2..N:
      m   = b_i − a_i · C'_{i-1}          # 3×3
      C'_i = m^{-1} c_i                    # 3×3 求逆（小，固定 3×3）
      d'_i = m^{-1} (d_i − a_i · d'_{i-1})
回代：
  Δx_N = d'_N
  for i = N-1..1:  Δx_i = d'_i − C'_i · Δx_{i+1}
```

每步只涉及 $3\times3$ 矩阵求逆/乘法，$O(N)$。这是 IMEX 单步的核心计算，比全隐式的满带状分解便宜得多。

## A.6 还需"抄"的其余两处（指明出处）

- **曲率对位置的二阶导（弯曲 Hessian）**：仅当你做**全隐式**（牛顿迭代要 Hessian）时才需要。本文 IMEX 主线**不需要**（弯曲在显式部分，只用一阶力）。若将来要，见 Bergou 2010 附录的二阶导表，或直接 autodiff。
- **扭转项（Bishop 标架、平行传输、扭转梯度）**：扩展位，见 Bergou 2008/2010 的 material frame / parallel transport 部分。本文 IMEX 主线把扭转放显式、不进隐式块，加它时再补。

> 一句话：**IMEX 拉伸+弯曲主线，需要的解析式就是 A.1–A.5——曲率二元组、它的三个 Jacobian、弯曲力、轴向刚度块、块 Thomas，全在上面，可直接照写。** 弯曲 Hessian 和扭转都不在主线必需里。
