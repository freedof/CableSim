# 验证与复算

在[快速开始](../README.md#quick-start)创建构建目录后执行：

```powershell
cmake --build build/quickstart --config Release --parallel 4
ctest --test-dir build/quickstart -C Release --output-on-failure -j 4
npm.cmd --prefix tools/dynamics_solver_web_viewer ci
npm.cmd --prefix tools/dynamics_solver_web_viewer run build
npm.cmd --prefix tools/dynamics_solver_web_viewer test
```

CMake 配置时需找到 Python 解释器以启用相应脚本测试。安装与启用条件不同可能导致登记数不同。用 `ctest --test-dir build/quickstart -C Release -N` 列出实际测试。

<a id="f23-static"></a>
<a id="assessment-checks"></a>
- [静力平衡](../work/dynamics_solver_cpp/tests/run_case_static_equilibrium.py)：与未平衡初态分开。步长建议不代表物理解已收敛。
<a id="f24-surface"></a>
<a id="f24-normal-basis"></a>
- [接触面](../work/dynamics_solver_cpp/tests/run_case_contact_surface.py)和[局部坐标](../work/dynamics_solver_cpp/tests/run_case_contact_basis.py)：区分接触判定、压力和摩擦。
<a id="f25-3a"></a>
<a id="f25-3b"></a>
<a id="f25-3c"></a>
<a id="f25-3c2"></a>
<a id="f25-3c3"></a>
- 轴向材料：[线性参考](../work/dynamics_solver_cpp/tests/data/f25_linear_reference.csv)、[非线性动态](../work/dynamics_solver_cpp/tests/run_case_axial_curve_dynamics.py)、[分段材料](../work/dynamics_solver_cpp/tests/run_case_axial_curve_sections.py)和[二次杆](../work/dynamics_solver_cpp/tests/run_case_quadratic_curve.py)。

[验证范围](solver-verification-roadmap.md) · [MoorDyn 交叉对照](../tools/f14_moordyn/README.md)
