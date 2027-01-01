# freedof CableSim

**Underwater cable dynamics in C++17** · [Apache 2.0](LICENSE) · [中文首页](README.md)

CableSim models how a flexible cable moves and carries tension under currents, prescribed platform motion, payout, retrieval and seabed contact. Run a JSON case locally and inspect the result in an offline 3D report, or use the optional [web workbench](tools/dynamics_solver_web_viewer/README.md) for interactive setup and comparison.

![A 10 m cable swings in a current. The graph tracks tip clearance above the seabed.](docs/media/seabed.svg)

A 1.25 m/s current carries the free end across the seabed. The dashed line traces the tip. The shaded interval marks saved frames with a positive normal contact force at the tip. [Case input](examples/seabed.json) · [30-second replay](docs/media/seabed.mp4) · [Reproduction steps](examples/README.md#seabed)

## Run a case locally

This walkthrough was tested with CMake 3.26, a C++17 compiler and Python 3.8. The report generator uses the standard library. No database, account or model service is required. From the repository root in Windows PowerShell with Visual Studio 2019 C++ Build Tools, run the following commands.

```powershell
cmake -S work/dynamics_solver_cpp -B build/quickstart -G "Visual Studio 16 2019" -A x64
cmake --build build/quickstart --config Release --target dynamics_solver_run_case --parallel 4

$solver = ".\build\quickstart\Release\dynamics_solver_run_case.exe"
& $solver --case-config examples/vertical/flow.json --output build/flow
python tools/dynamics_solver_report/render_report.py --input build/flow --output build/flow/report.html
Invoke-Item build/flow/report.html
```

The example starts with a vertical 10 m line in a 0.5 m/s current. In `build/flow/summary_history.csv`, the first segment tension (`fairlead_tension`) peaks at **19.8288 N** in the saved frames at 0.20 s and reaches **11.9627 N** at 5 s. The output contains 501 frames, one every 10 steps including the initial state.

[Compare four starting conditions and time-step settings](examples/README.md#vertical) · [Report format](tools/dynamics_solver_report/README.md)

## Physics and validation

| Topic | Entry point |
| --- | --- |
| Lumped lines, axial and bending models, quadratic rods | [Model selection and limits](docs/element-selection-guide.md) |
| Implicit–explicit time integration | [Axial IMEX](work/dynamics_solver_cpp/src/time/imex_axial.cpp) and [block tridiagonal solve](work/dynamics_solver_cpp/src/time/block_tridiagonal_solver.cpp) |
| Remeshing and state transfer | [Payout and retrieval cycle](work/dynamics_solver_cpp/cases/f02_uniform_current/three-node-hold-cycle.md) |
| Coupled sticking and sliding | [Two adjacent contacts](work/dynamics_solver_cpp/cases/f08_normal_contact/adjacent-stick-slip.md) |
| Solver API | [Step, state and diagnostics](work/dynamics_solver_cpp/include/dynamics_solver/dynamics_solver.h) |

The [MoorDyn-C 2.7.2 comparison](tools/f14_moordyn/README.md) uses a separate 3 m line. At 24 elements and a 0.03125 ms step, the two peak normal forces differ by 0.000472 N. Refining from 12 to 24 elements still changes the CableSim peak by about 29%. Grid convergence and experimental validation remain separate questions. The external comparison includes known failures and is separate from CTest.

Build all test targets before running the default suite. The external comparisons run separately.

```powershell
cmake --build build/quickstart --config Release --parallel 4
ctest --test-dir build/quickstart -C Release --output-on-failure -j 4
```

## Web workbench

![The workbench displays cable geometry, a tension history and the assistant](docs/media/workbench.png)

The workbench provides 3D modeling, material and mesh configuration, replay and comparison. It requires a [service and database setup](docs/workbench-deployment.md). The optional AI assistant also requires a configured model provider.

Extract the **public source archive**. With Docker Compose (Linux x86-64 containers) and Python 3.9+, double-click `start.bat` on Windows or run `bash start.sh` on Linux in the directory containing `compose.yaml`.

On first login only, run `admin.bat` or `bash admin.sh` in a private terminal. Store the generated password before typing OK to remove the initial copy. Open http://127.0.0.1:8765/ and create a regular account. The assistant is optional and off by default. Run `assistant.bat` or `bash assistant.sh` to enable the service as a manager, then configure a personal or shared model. Verify the provider and test the connection before saving. Use the corresponding `status`, `stop`, `backup` and `update` launchers. Backups contain secrets. Keep `.env`, `.cablesim` and all five volumes private and intact. Do not use `down -v`.

For a reproducible issue, include the smallest shareable JSON input, build version, platform, command and expected result. Remove credentials and private project data.

## License

The [Apache License, Version 2.0](LICENSE) (SPDX identifier `Apache-2.0`) covers the original freedof CableSim code, example configurations, original documentation and three demo assets: the [workbench screenshot](docs/media/workbench.png), [seabed animation](docs/media/seabed.svg) and [replay video](docs/media/seabed.mp4). See [NOTICE](NOTICE) for project attribution.

Third-party components retain their own licenses. See the [dependency and distribution inventory](docs/dependencies.md). Include [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) when redistributing the bundled web workbench assets.
