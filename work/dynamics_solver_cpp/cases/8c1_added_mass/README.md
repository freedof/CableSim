# 8C-1：不跨节点的水下收放缆

[case.json](case.json) 是正式 run_case 输入。3 m 水平缆，0.5 m 名义单元，固定导缆口，静水，有湿重和水阻力。速度指令从 +0.05 m/s 在 2 s 内线性变为 −0.05 m/s，1 s 时换向。任意时刻的水中参考长度是 3 + 0.05(t − t²/2) m，节点始终为 7 个。附加质量不改变该指令、不改变湿重。

## 物理与实现

单位材料长的附加水惯性是方向矩阵：沿缆方向为 ρA Ca_t，任一法向为 ρA Ca_n。加上结构线质量得到 H。每条边用水中参考长度 L，装配两个对角块 LH/3 和两个相邻块 LH/6；第一个移动单元已有的材料加速度修正 g 同样贡献 (LH/3)g 和 (LH/6)g。当前切向在每次 IMEX 步内冻结，不在牛顿迭代里重新旋转。已有集总质量路线不叠加到一致质量块上。

本例结构线质量 0.5 kg/m，直径 0.05 m，水密度 1025 kg/m³，Ca_n=1、Ca_t=0，法向有效线质量为 2.5126 kg/m，切向为 0.5 kg/m。对完全自由的直单元施加均匀 1 N/m 的横向载荷，理论加速度从 2.000 降至 0.398 m/s²；同量切向载荷仍是 2.000 m/s²。这是局部验算，不是整根有约束缆的末端加速度。

## 动力结果

| 时刻 (s) | 水中参考长度 (m) | 无附加质量末端 z (m) | 开启末端 z (m) | 开启且步长减半 (m) |
| ---: | ---: | ---: | ---: | ---: |
| 0.1 | 3.00475 | −0.007719 | −0.001947 | −0.001935 |
| 1.0 | 3.02500 | −0.142269 | −0.108226 | −0.108150 |
| 2.0 | 3.00000 | −0.292991 | −0.258325 | −0.258245 |

比较仅改变 Ca_n；基准 dt=0.00125 s。两种算法放出去又收回来同样的材料长度，但有附加质量的缆起初下沉较慢。2 s 时等效水动能约 0.05476 J，Ca_n=Ca_t=0 时为零。摘要及采样历史中的 `consistent_water_momentum_x/y/z`、`consistent_water_kinetic_energy` 只用于一致附加惯性路线（其他模式不计算，填零）；前者是有效惯性动量，不是实际有这么多水穿过导缆口。

缆自身的材料收支仍用结构线质量；水对缆的惯性反力计入外力。2 s 时，基准/半步/四分之一步的结构动量残差为 0.001011/0.000504/0.000253 kg·m/s；结构能量残差为 −1.557/−1.528/−1.451 mJ。末端位置稳定不代表能量残差已收敛为零；还未验收跨节点、非静水环境或缆与流体的完整能量交换。不含波浪或 Froude–Krylov 载荷。

## 复现与快速检查

```powershell
work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe --case-config work/dynamics_solver_cpp/cases/8c1_added_mass/case.json --output work/dynamics_solver_cpp/run_8c1_added_mass
work/dynamics_solver_cpp/build-msvc/Release/dynamics_solver_run_case.exe --case-config work/dynamics_solver_cpp/cases/8c1_added_mass/case.json --ca-n 0 --output work/dynamics_solver_cpp/run_8c1_added_mass_ca0
ctest --test-dir work/dynamics_solver_cpp/build-msvc -C Release -L added_mass --output-on-failure
```

固定长度对照需要同样的质量离散（`model.consistent_mass_enabled=true`）；对比非线性时间推进时也保持积分选项一致。本例未开启 8C-2a 的 `water_collinear_events_enabled`，遇到第一个拆/合边事件会明确返回失败，结果对应最后一个接受步，不是自动改用旧质量映射。
