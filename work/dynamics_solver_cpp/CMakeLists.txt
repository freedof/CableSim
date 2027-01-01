cmake_minimum_required(VERSION 3.16)

project(dynamics_solver_cpp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(dynamics_solver_core
    src/core/dynamics_solver.cpp
    src/core/static_equilibrium.cpp
    src/model/fixed_length_topology.cpp
    src/model/payout_retrieval_topology.cpp
    src/model/mass_properties.cpp
    src/model/line_inertia.cpp
    src/model/tension_controller.cpp
    src/model/axial_force_curve.cpp
    src/model/uniform_property_field.cpp
    src/model/centerline_lumped_model.cpp
    src/model/der_axial_model.cpp
    src/model/quadratic_axial_segment.cpp
    src/model/quadratic_rod.cpp
    src/time/quadratic_retry.cpp
    src/time/quadratic_axial_step.cpp
    src/model/der_axial_bending_model.cpp
    src/physics/force_assembler.cpp
    src/physics/constant_environment_field.cpp
    src/physics/fixed_tow_point_boundary.cpp
    src/physics/prescribed_tow_point_boundary.cpp
    src/physics/platform_pose_trajectory.cpp
    src/physics/basic_force_models.cpp
    src/physics/seabed_height_field.cpp
    src/physics/seabed_contact_model.cpp
    src/physics/tow_connection_model.cpp
    src/time/block_tridiagonal_solver.cpp
    src/time/imex_axial.cpp
    src/time/semi_implicit_euler.cpp
    src/time/topology_event_stabilizer.cpp
    src/io/axial_curve_csv.cpp
    src/io/result_writer.cpp
)

target_include_directories(dynamics_solver_core
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)

add_executable(dynamics_solver_retrieval_remesh_audit EXCLUDE_FROM_ALL
    scripts/retrieval_remesh_audit/replay.cpp)
target_link_libraries(dynamics_solver_retrieval_remesh_audit PRIVATE dynamics_solver_core)

if (MSVC)
    target_compile_options(dynamics_solver_core PRIVATE /W4 /permissive-)
else()
    target_compile_options(dynamics_solver_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(dynamics_solver_core_tests
    tests/core_framework_tests.cpp
)

target_link_libraries(dynamics_solver_core_tests
    PRIVATE dynamics_solver_core
)
add_executable(dynamics_solver_second_stage_tests
    tests/second_stage_physics_tests.cpp
)

target_link_libraries(dynamics_solver_second_stage_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_second_stage_validation
    tests/second_stage_validation.cpp
)

target_link_libraries(dynamics_solver_second_stage_validation
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_fourth_stage_imex_axial_tests
    tests/fourth_stage_imex_axial_tests.cpp
)

target_link_libraries(dynamics_solver_fourth_stage_imex_axial_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_fourth_stage_der_bending_tests
    tests/fourth_stage_der_bending_tests.cpp
)

target_link_libraries(dynamics_solver_fourth_stage_der_bending_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_stage_regression_tests
    tests/stage_regression_tests.cpp
)

target_link_libraries(dynamics_solver_stage_regression_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_motion_boundary_tests
    tests/motion_boundary_tests.cpp
)

target_link_libraries(dynamics_solver_motion_boundary_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_tow_connection_tests
    tests/tow_connection_tests.cpp
)

target_link_libraries(dynamics_solver_tow_connection_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_sixth_stage_contact_tests
    tests/sixth_stage_contact_tests.cpp
)

target_link_libraries(dynamics_solver_sixth_stage_contact_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_seventh_stage_external_load_tests
    tests/seventh_stage_external_load_tests.cpp
)

target_link_libraries(dynamics_solver_seventh_stage_external_load_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_eighth_stage_payout_retrieval_tests
    tests/eighth_stage_payout_retrieval_tests.cpp
)

target_link_libraries(dynamics_solver_eighth_stage_payout_retrieval_tests
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_core_demo
    apps/core_demo.cpp
)

target_link_libraries(dynamics_solver_core_demo
    PRIVATE dynamics_solver_core
)

add_executable(dynamics_solver_second_stage_demo
    apps/second_stage_demo.cpp
)

target_link_libraries(dynamics_solver_second_stage_demo
    PRIVATE dynamics_solver_core
)

add_library(dynamics_solver_case_driver STATIC apps/run_case.cpp apps/fixed_wet_rod_run.cpp)
target_link_libraries(dynamics_solver_case_driver PUBLIC dynamics_solver_core)
add_executable(dynamics_solver_run_case apps/run_case_main.cpp)
target_link_libraries(dynamics_solver_run_case PRIVATE dynamics_solver_case_driver)

enable_testing()
add_executable(dynamics_solver_f08_adjacent_contacts tests/f08_adjacent_contacts.cpp)
add_executable(dynamics_solver_f08_adjacent_events tests/f08_adjacent_events.cpp tests/f08_retrieval_local_dt.cpp)
add_executable(dynamics_solver_f08_inlet_mesh_probe EXCLUDE_FROM_ALL tests/f08_inlet_mesh_probe.cpp)
target_link_libraries(dynamics_solver_f08_inlet_mesh_probe PRIVATE dynamics_solver_case_driver)
target_link_libraries(dynamics_solver_f08_adjacent_events PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f08_adjacent_contact_events COMMAND dynamics_solver_f08_adjacent_events
    ${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/adjacent_stick_events.json)
set_tests_properties(dynamics_solver_f08_adjacent_contact_events PROPERTIES LABELS "contact;added_mass;payout;remesh")
target_link_libraries(dynamics_solver_f08_adjacent_contacts PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f08_adjacent_stick_slip COMMAND dynamics_solver_f08_adjacent_contacts
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/adjacent_stick_slip.json")
set_tests_properties(dynamics_solver_f08_adjacent_stick_slip PROPERTIES LABELS "contact;added_mass;payout")
add_executable(dynamics_solver_f08_stick_pair tests/f08_stick_pair.cpp)
target_link_libraries(dynamics_solver_f08_stick_pair PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f08_remote_stick COMMAND dynamics_solver_f08_stick_pair
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/single_stick_pair.json")
set_tests_properties(dynamics_solver_f08_remote_stick PROPERTIES LABELS "contact;added_mass;remesh")
add_executable(dynamics_solver_f08_event_pair tests/f08_event_pair.cpp)
target_link_libraries(dynamics_solver_f08_event_pair PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f08_remote_contact_events COMMAND dynamics_solver_f08_event_pair
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/single_event_pair.json"
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/case.json")
set_tests_properties(dynamics_solver_f08_remote_contact_events PROPERTIES LABELS "contact;added_mass;remesh")
add_executable(dynamics_solver_f08_normal_contact tests/f08_normal_contact.cpp)
target_link_libraries(dynamics_solver_f08_normal_contact PRIVATE dynamics_solver_case_driver)
foreach(f08_check deep cycle guards)
    add_test(NAME dynamics_solver_f08_${f08_check} COMMAND dynamics_solver_f08_normal_contact
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f08_normal_contact/case.json" ${f08_check})
    set_tests_properties(dynamics_solver_f08_${f08_check} PROPERTIES LABELS "added_mass;contact;payout")
endforeach()
add_executable(dynamics_solver_f05_platform tests/f05_platform.cpp)
target_link_libraries(dynamics_solver_f05_platform PRIVATE dynamics_solver_case_driver)
foreach(f05_case translation rotation heave_hold)
    add_test(NAME dynamics_solver_f05_${f05_case} COMMAND dynamics_solver_f05_platform
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f05_platform_pose/${f05_case}.json" ${f05_case})
endforeach()
add_executable(dynamics_solver_f02_current_test tests/f02_current_test.cpp)
target_link_libraries(dynamics_solver_f02_current_test PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f02_uniform_current COMMAND dynamics_solver_f02_current_test
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f02_uniform_current/case.json")
set_tests_properties(dynamics_solver_f02_uniform_current PROPERTIES LABELS "fast;added_mass;payout")
add_executable(dynamics_solver_f02_event_pair tests/f02_event_pair.cpp)
add_executable(dynamics_solver_f18_wet_pair tests/f18_wet_pair.cpp)
target_link_libraries(dynamics_solver_f18_wet_pair PRIVATE dynamics_solver_case_driver)
target_link_libraries(dynamics_solver_f02_event_pair PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_f02_single_event_pair COMMAND dynamics_solver_f02_event_pair
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f02_uniform_current/single_event_pair.json")
set_tests_properties(dynamics_solver_f02_single_event_pair PROPERTIES LABELS "fast;added_mass;payout")
add_test(NAME dynamics_solver_f02_three_node_round_trip COMMAND dynamics_solver_f02_event_pair
    "${CMAKE_CURRENT_SOURCE_DIR}/cases/f02_uniform_current/three_node_round_trip.json" --three-nodes)
set_tests_properties(dynamics_solver_f02_three_node_round_trip PROPERTIES LABELS "added_mass;payout;retrieval")
add_executable(dynamics_solver_fairlead_mesh tests/fairlead_mesh_tests.cpp)
target_link_libraries(dynamics_solver_fairlead_mesh PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_fairlead_mesh COMMAND dynamics_solver_fairlead_mesh)
set_tests_properties(dynamics_solver_fairlead_mesh PROPERTIES LABELS "fast;added_mass;remesh;retrieval")
add_executable(dynamics_solver_uniform_tension_release_test
    tests/uniform_tension_release_test.cpp)
target_link_libraries(dynamics_solver_uniform_tension_release_test PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_payout_uniform_tension_release COMMAND dynamics_solver_uniform_tension_release_test)
set_tests_properties(dynamics_solver_payout_uniform_tension_release PROPERTIES LABELS "fast;payout")
add_test(NAME dynamics_solver_uniform_tension_retrieval COMMAND dynamics_solver_uniform_tension_release_test retrieval)
set_tests_properties(dynamics_solver_uniform_tension_retrieval PROPERTIES LABELS "fast;retrieval")
add_test(NAME dynamics_solver_adaptive_retrieval_patch COMMAND dynamics_solver_uniform_tension_release_test adaptive-retrieval)
set_tests_properties(dynamics_solver_adaptive_retrieval_patch PROPERTIES LABELS "fast;retrieval")
add_executable(dynamics_solver_payout_review_regression_tests tests/payout_review_regression_tests.cpp)
target_link_libraries(dynamics_solver_payout_review_regression_tests PRIVATE dynamics_solver_core)
foreach(group motion loads events)
    add_test(NAME dynamics_solver_payout_review_${group}
        COMMAND dynamics_solver_payout_review_regression_tests ${group})
endforeach()
find_package(Python3 COMPONENTS Interpreter)
if(Python3_Interpreter_FOUND)
    add_test(NAME dynamics_solver_static_equilibrium
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_static_equilibrium.py"
            $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_static_equilibrium PROPERTIES LABELS "fast;initialization")
    add_test(NAME dynamics_solver_contact_basis
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_contact_basis.py"
            $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_contact_basis PROPERTIES LABELS "fast;contact;initialization")
    add_test(NAME dynamics_solver_contact_surface
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_contact_surface.py"
            $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_contact_surface PROPERTIES LABELS "contact;initialization")
    add_test(NAME dynamics_solver_material_sections
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_material_sections.py"
            $<TARGET_FILE:dynamics_solver_run_case>)
    add_test(NAME dynamics_solver_run_case_polyline
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_polyline.py"
            $<TARGET_FILE:dynamics_solver_run_case>)
    add_test(NAME dynamics_solver_run_case_friction_defaults
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_friction_defaults.py"
        $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/7b_config_equivalence/flat_seabed_friction.json")
    set_tests_properties(dynamics_solver_run_case_friction_defaults PROPERTIES LABELS "fast;contact;config")
    add_test(NAME dynamics_solver_run_case_quadratic_release
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_quadratic_release.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_run_case_quadratic_release PROPERTIES LABELS "fast;bending;payout;config")
    add_test(NAME dynamics_solver_bilinear_cases COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/bilinear_cases.py" $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_bilinear_cases PROPERTIES LABELS "fast;axial;config")
    add_test(NAME dynamics_solver_centerline_mass_round_trip COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f02_uniform_current/centerline_mass_cycle.py" $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_centerline_mass_round_trip PROPERTIES LABELS "integration;inertia;payout")
    add_test(NAME dynamics_solver_der_bending_wet_cycle COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/der_bending_wet_cycle.py" $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_der_bending_wet_cycle PROPERTIES LABELS "integration;bending;inertia;payout")
    add_test(NAME dynamics_solver_run_case_quadratic_retry
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_quadratic_retry.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_run_case_quadratic_retry PROPERTIES LABELS "fast;bending;payout;config")
    add_test(NAME dynamics_solver_t03_material_load_json
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_material_load.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    add_test(NAME dynamics_solver_run_case_fairlead_mesh
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_fairlead_mesh.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c_fairlead_mesh/case.json")
    set_tests_properties(dynamics_solver_run_case_fairlead_mesh PROPERTIES LABELS "fast;remesh;retrieval")
    add_test(NAME dynamics_solver_graded_wet_round_trip
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_wet_retrieval_trial.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c_fairlead_mesh/full_cycle_projected.json")
    set_tests_properties(dynamics_solver_graded_wet_round_trip PROPERTIES LABELS "added_mass;remesh;retrieval")
    add_test(NAME dynamics_solver_run_case_8c1_added_mass
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_8c1_added_mass.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c1_added_mass/case.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/cases/f02_uniform_current/case.json")
    set_tests_properties(dynamics_solver_run_case_8c1_added_mass PROPERTIES LABELS "added_mass")
    add_test(NAME dynamics_solver_run_case_8c2a_water_event
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_8c2a_water_event.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c2a_collinear_water/case.json")
    set_tests_properties(dynamics_solver_run_case_8c2a_water_event PROPERTIES LABELS "fast;added_mass")
    add_test(NAME dynamics_solver_run_case_speed_table
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_speed_table.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c_straight_round_trip/full_cycle.json")
    set_tests_properties(dynamics_solver_run_case_speed_table PROPERTIES LABELS "fast;retrieval")
    add_test(NAME dynamics_solver_run_case_8c2b_bent_release
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_8c2b_bent_release.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8c2b_water_corner/case.json")
    set_tests_properties(dynamics_solver_run_case_8c2b_bent_release PROPERTIES LABELS "fast;added_mass")
    add_test(NAME dynamics_solver_three_dynamic_retrievals
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_retrieval_three_events.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8a_retrieval_three_events/case.json")
    set_tests_properties(dynamics_solver_three_dynamic_retrievals PROPERTIES LABELS "retrieval")
    add_test(NAME dynamics_solver_adaptive_three_retrievals
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_retrieval_three_events.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8a_retrieval_three_events/adaptive.json" adaptive)
    set_tests_properties(dynamics_solver_adaptive_three_retrievals PROPERTIES LABELS "retrieval")
    add_test(NAME dynamics_solver_tension_disturbance
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_tension_disturbance.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8a4_tension_disturbance/case.json")
    set_tests_properties(dynamics_solver_tension_disturbance PROPERTIES LABELS "payout;control")
    add_test(NAME dynamics_solver_run_case_tension_control
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_tension_control_checks.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8a4_fairlead_tension/case.json")
    set_tests_properties(dynamics_solver_run_case_tension_control PROPERTIES LABELS "payout;control")
    add_test(NAME dynamics_solver_run_case_release_split
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_release_split_checks.py"
            $<TARGET_FILE:dynamics_solver_run_case> "${CMAKE_CURRENT_SOURCE_DIR}/cases/8a3_release_split/case.json")
    add_test(NAME dynamics_solver_run_case_failure_checks
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_failure_checks.py"
            --exe $<TARGET_FILE:dynamics_solver_run_case>)
endif()
add_executable(dynamics_solver_eighth_stage_material_transport_tests tests/eighth_stage_material_transport_tests.cpp)
target_link_libraries(dynamics_solver_eighth_stage_material_transport_tests PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_eighth_stage_material_transport_tests COMMAND dynamics_solver_eighth_stage_material_transport_tests)
add_test(NAME dynamics_solver_8c1_consistent_added_mass COMMAND dynamics_solver_eighth_stage_material_transport_tests --water)
set_tests_properties(dynamics_solver_8c1_consistent_added_mass PROPERTIES LABELS "fast;added_mass")
add_test(NAME dynamics_solver_8c2a_water_remesh COMMAND dynamics_solver_eighth_stage_material_transport_tests --water-events)
set_tests_properties(dynamics_solver_8c2a_water_remesh PROPERTIES LABELS "fast;added_mass")
add_executable(dynamics_solver_straight_water_round_trip tests/straight_water_round_trip.cpp)
target_link_libraries(dynamics_solver_straight_water_round_trip PRIVATE dynamics_solver_case_driver)

# Manual comparison, including a known discrepancy; not a pass/fail regression.
add_executable(dynamics_solver_t01_t03_t04 tests/t01_t03_t04.cpp)
target_link_libraries(dynamics_solver_t01_t03_t04 PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_t03_material_load
    COMMAND dynamics_solver_t01_t03_t04 --t03 "${CMAKE_CURRENT_BINARY_DIR}/t03_material_load"
    --case-config "${CMAKE_CURRENT_SOURCE_DIR}/cases/t03_material_load/case.json")
add_test(NAME dynamics_solver_t04_directional_friction
    COMMAND dynamics_solver_t01_t03_t04 --t04 "${CMAKE_CURRENT_BINARY_DIR}/t04_directional_friction")
add_executable(dynamics_solver_combination_round2 EXCLUDE_FROM_ALL
    tests/combination_round2/main.cpp tests/combination_round2/fixed.cpp tests/combination_round2/transport.cpp)
target_link_libraries(dynamics_solver_combination_round2 PRIVATE dynamics_solver_case_driver)
add_test(NAME dynamics_solver_8c_straight_water_round_trip_guard COMMAND dynamics_solver_straight_water_round_trip)
set_tests_properties(dynamics_solver_8c_straight_water_round_trip_guard PROPERTIES LABELS "fast;added_mass;retrieval")
add_test(NAME dynamics_solver_8c_straight_water_merge_pair COMMAND dynamics_solver_straight_water_round_trip --compare-merge)
set_tests_properties(dynamics_solver_8c_straight_water_merge_pair PROPERTIES LABELS "fast;added_mass;retrieval")
add_test(NAME dynamics_solver_8c_full_cycle COMMAND dynamics_solver_straight_water_round_trip
    --full-cycle --case-config ${CMAKE_CURRENT_SOURCE_DIR}/cases/8c_straight_round_trip/full_cycle.json)
set_tests_properties(dynamics_solver_8c_full_cycle PROPERTIES LABELS "added_mass;retrieval")
add_executable(dynamics_solver_frozen_water_corner tests/frozen_water_corner.cpp)
target_link_libraries(dynamics_solver_frozen_water_corner PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_8c2b_water_corner COMMAND dynamics_solver_frozen_water_corner)
add_test(NAME dynamics_solver_wet_retrieval_trial COMMAND dynamics_solver_frozen_water_corner --projected-retrieval)
add_test(NAME dynamics_solver_wet_retrieval_2deg COMMAND dynamics_solver_frozen_water_corner --direct-2deg)
set_tests_properties(dynamics_solver_wet_retrieval_2deg PROPERTIES LABELS "fast;added_mass;remesh;retrieval")
set_tests_properties(dynamics_solver_wet_retrieval_trial PROPERTIES LABELS "fast;added_mass;remesh;retrieval")
set_tests_properties(dynamics_solver_8c2b_water_corner PROPERTIES LABELS "fast;added_mass;remesh")
add_test(NAME dynamics_solver_8c2b_two_degree_forced_arc COMMAND dynamics_solver_frozen_water_corner --two-degree)
set_tests_properties(dynamics_solver_8c2b_two_degree_forced_arc PROPERTIES LABELS "fast;added_mass;remesh")
add_test(NAME dynamics_solver_8c2b_two_degree_cut_scan COMMAND dynamics_solver_frozen_water_corner --cut-scan)
set_tests_properties(dynamics_solver_8c2b_two_degree_cut_scan PROPERTIES LABELS "fast;added_mass;remesh")
add_executable(dynamics_solver_continuous_water_retrieval tests/continuous_water_retrieval.cpp)
target_link_libraries(dynamics_solver_continuous_water_retrieval PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_8c2b_continuous_retrieval COMMAND dynamics_solver_continuous_water_retrieval)
set_tests_properties(dynamics_solver_8c2b_continuous_retrieval PROPERTIES LABELS "added_mass;remesh;retrieval")
add_test(NAME dynamics_solver_8c2b_adaptive_patch COMMAND dynamics_solver_continuous_water_retrieval --adaptive)
set_tests_properties(dynamics_solver_8c2b_adaptive_patch PROPERTIES LABELS "added_mass;remesh;retrieval")
add_test(NAME dynamics_solver_core_tests COMMAND dynamics_solver_core_tests)
add_test(NAME dynamics_solver_second_stage_tests COMMAND dynamics_solver_second_stage_tests)
add_test(NAME dynamics_solver_second_stage_validation COMMAND dynamics_solver_second_stage_validation)
add_test(NAME dynamics_solver_fourth_stage_imex_axial_tests COMMAND dynamics_solver_fourth_stage_imex_axial_tests)
add_test(NAME dynamics_solver_fourth_stage_der_bending_tests COMMAND dynamics_solver_fourth_stage_der_bending_tests)
add_test(NAME dynamics_solver_stage_regression_tests COMMAND dynamics_solver_stage_regression_tests)
add_test(NAME dynamics_solver_motion_boundary_tests COMMAND dynamics_solver_motion_boundary_tests)
add_test(NAME dynamics_solver_tow_connection_tests COMMAND dynamics_solver_tow_connection_tests)
add_test(NAME dynamics_solver_sixth_stage_contact_tests COMMAND dynamics_solver_sixth_stage_contact_tests)
add_test(NAME dynamics_solver_seventh_stage_external_load_tests COMMAND dynamics_solver_seventh_stage_external_load_tests)
add_test(NAME dynamics_solver_eighth_stage_payout_retrieval_tests COMMAND dynamics_solver_eighth_stage_payout_retrieval_tests)
add_executable(dynamics_solver_frozen_bending_remesh tests/frozen_bending_remesh.cpp tests/f09_moving_split.cpp)
add_executable(dynamics_solver_f09_der_end_approach tests/f09_der_end_approach.cpp)
add_executable(dynamics_solver_bilinear_material tests/bilinear_material.cpp)
target_link_libraries(dynamics_solver_bilinear_material PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_bilinear_material COMMAND dynamics_solver_bilinear_material)
set_tests_properties(dynamics_solver_bilinear_material PROPERTIES LABELS "fast;axial")

add_executable(dynamics_solver_axial_curve_probe apps/axial_curve_probe.cpp)
target_link_libraries(dynamics_solver_axial_curve_probe PRIVATE dynamics_solver_core)
add_executable(dynamics_solver_axial_curve_tests tests/axial_force_curve.cpp)
target_link_libraries(dynamics_solver_axial_curve_tests PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_axial_curve COMMAND dynamics_solver_axial_curve_tests)
set_tests_properties(dynamics_solver_axial_curve PROPERTIES LABELS "fast;axial")
add_executable(dynamics_solver_quadratic_curve_tests tests/quadratic_axial_curve.cpp)
target_link_libraries(dynamics_solver_quadratic_curve_tests PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_quadratic_curve COMMAND dynamics_solver_quadratic_curve_tests)
set_tests_properties(dynamics_solver_quadratic_curve PROPERTIES LABELS "fast;axial;bending")
if(Python3_Interpreter_FOUND)
    add_test(NAME dynamics_solver_axial_curve_replay COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_axial_curve.py"
        $<TARGET_FILE:dynamics_solver_run_case> $<TARGET_FILE:dynamics_solver_axial_curve_probe>)
    set_tests_properties(dynamics_solver_axial_curve_replay PROPERTIES LABELS "axial;config;regression")
    add_test(NAME dynamics_solver_axial_curve_dynamics COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_axial_curve_dynamics.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_axial_curve_dynamics PROPERTIES LABELS "axial;config;regression")
    add_test(NAME dynamics_solver_axial_curve_sections COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_axial_curve_sections.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_axial_curve_sections PROPERTIES LABELS "axial;bending;config;regression")
    add_test(NAME dynamics_solver_run_case_quadratic_curve COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_case_quadratic_curve.py"
        $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_run_case_quadratic_curve PROPERTIES LABELS "axial;bending;config;regression")
endif()
target_link_libraries(dynamics_solver_f09_der_end_approach PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_f09_der_end_approach COMMAND dynamics_solver_f09_der_end_approach)
add_test(NAME dynamics_solver_bilinear_end_approach COMMAND dynamics_solver_f09_der_end_approach --bilinear-check)
set_tests_properties(dynamics_solver_bilinear_end_approach PROPERTIES LABELS "fast;axial;bending")
set_tests_properties(dynamics_solver_f09_der_end_approach PROPERTIES LABELS "bending;verification")
add_executable(dynamics_solver_f18_quadratic_axial tests/f18_quadratic_axial.cpp)
add_executable(dynamics_solver_f18_quadratic_rod tests/f18_quadratic_rod.cpp)
add_executable(dynamics_solver_f18_frozen_span_probe EXCLUDE_FROM_ALL tests/f18_frozen_span_probe.cpp)
add_executable(dynamics_solver_f18_pure_bending EXCLUDE_FROM_ALL tests/f18_pure_bending.cpp)
target_link_libraries(dynamics_solver_f18_pure_bending PRIVATE dynamics_solver_core)
add_executable(dynamics_solver_f18_step_replay EXCLUDE_FROM_ALL tests/f18_step_replay.cpp)
target_link_libraries(dynamics_solver_f18_step_replay PRIVATE dynamics_solver_core)
add_executable(dynamics_solver_f18_inlet_mesh_ab EXCLUDE_FROM_ALL tests/f18_inlet_mesh_ab.cpp)
target_link_libraries(dynamics_solver_f18_inlet_mesh_ab PRIVATE dynamics_solver_core)
add_executable(dynamics_solver_f18_full_payout EXCLUDE_FROM_ALL tests/f18_full_payout.cpp)
target_link_libraries(dynamics_solver_f18_full_payout PRIVATE dynamics_solver_core)
add_executable(dynamics_solver_f18_end_approach EXCLUDE_FROM_ALL tests/f18_end_approach.cpp)
target_link_libraries(dynamics_solver_f18_end_approach PRIVATE dynamics_solver_core)
target_link_libraries(dynamics_solver_f18_frozen_span_probe PRIVATE dynamics_solver_core)
target_link_libraries(dynamics_solver_f18_quadratic_rod PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_f18_quadratic_rod COMMAND dynamics_solver_f18_quadratic_rod)
set_tests_properties(dynamics_solver_f18_quadratic_rod PROPERTIES LABELS "fast;axial;bending;remesh")
target_link_libraries(dynamics_solver_f18_quadratic_axial PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_f18_quadratic_axial COMMAND dynamics_solver_f18_quadratic_axial)
set_tests_properties(dynamics_solver_f18_quadratic_axial PROPERTIES LABELS "fast;axial;remesh")
add_executable(dynamics_solver_f18_merge_transient tests/f18_merge_transient.cpp)
target_link_libraries(dynamics_solver_f18_merge_transient PRIVATE dynamics_solver_core)
if(Python3_Interpreter_FOUND)
    add_test(NAME dynamics_solver_f18_merge_transient COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/scripts/f18_merge_comparison.py" $<TARGET_FILE:dynamics_solver_f18_merge_transient>)
    set_tests_properties(dynamics_solver_f18_merge_transient PROPERTIES LABELS "fast;axial;remesh")
    add_test(NAME dynamics_solver_f18_fixed_wet_unload COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f18_fixed_wet/compare.py" $<TARGET_FILE:dynamics_solver_run_case>)
    set_tests_properties(dynamics_solver_f18_fixed_wet_unload PROPERTIES LABELS "wet;bending;regression")
    add_test(NAME dynamics_solver_f18_wet_event_pair COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f18_wet_pair/run.py" $<TARGET_FILE:dynamics_solver_f18_wet_pair>)
    set_tests_properties(dynamics_solver_f18_wet_event_pair PROPERTIES LABELS "wet;bending;remesh;regression")
    add_test(NAME dynamics_solver_f18_wet_three_pairs COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/cases/f18_wet_pair/three.py" $<TARGET_FILE:dynamics_solver_f18_wet_pair>)
    set_tests_properties(dynamics_solver_f18_wet_three_pairs PROPERTIES LABELS "wet;bending;remesh;regression")
endif()
target_link_libraries(dynamics_solver_frozen_bending_remesh PRIVATE dynamics_solver_core)
add_test(NAME dynamics_solver_frozen_bending_remesh COMMAND dynamics_solver_frozen_bending_remesh)
set_tests_properties(dynamics_solver_frozen_bending_remesh PROPERTIES LABELS "fast;bending;remesh")
add_test(NAME dynamics_solver_f09_circle_split_sweep COMMAND dynamics_solver_frozen_bending_remesh --circle-split-sweep)
set_tests_properties(dynamics_solver_f09_circle_split_sweep PROPERTIES LABELS "fast;bending;remesh")
add_test(NAME dynamics_solver_f09_moving_circle_split COMMAND dynamics_solver_frozen_bending_remesh --moving-circle-split)
set_tests_properties(dynamics_solver_f09_moving_circle_split PROPERTIES LABELS "bending;remesh;payout")
foreach(event split merge)
    add_test(NAME dynamics_solver_f09_material_${event} COMMAND dynamics_solver_frozen_bending_remesh
        --material-reference ${event} 32 6.25)
    set_tests_properties(dynamics_solver_f09_material_${event} PROPERTIES LABELS "bending;remesh")
endforeach()



