#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/core/piecewise_linear.h"
#include "run_case_driver.h"
#include "run_progress.h"
#include "fixed_wet_rod_run.h"
#include "quadratic_step_trace.h"
#include "dynamics_solver/io/result_writer.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/straight_axial.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/time/quadratic_retry.h"
#include "dynamics_solver/model/internal_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/seabed_height_field.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"
#include "dynamics_solver/time/semi_implicit_euler.h"
#include "dynamics_solver/time/time_integrator.h"

using namespace dynamics_solver;

namespace {

struct RunOptions {
    SolverCase cfg;
    bool require_static = false;
    bool static_preview = false;
    bool bilinear_element = false;
    bool legacy_compression_set = false;
    std::filesystem::path quadratic_case;
    std::filesystem::path output_dir = "run_output";
    bool max_steps_provided = false;
    bool friction_coefficient_provided = false;
    bool per_node_contact_fields = false;
    bool per_length_contact_fields = false;
    bool diameter_provided = false;
    int history_interval = 0;
    double release_history_window_s = 0.0;
    double retrieval_history_window_s = 0.0;
};

struct JsonValue {
    enum class Type {
        Null,
        Bool,
        Number,
        String,
        Array,
        Object
    };

    Type type = Type::Null;
    bool bool_value = false;
    double number_value = 0.0;
    std::string string_value;
    std::vector<JsonValue> array_items;
    std::map<std::string, JsonValue> object_items;
};

class JsonParser {
public:
    explicit JsonParser(std::string text) : text_(std::move(text)) {}

    JsonValue parse() {
        JsonValue value = parseValue();
        skipWhitespace();
        if (pos_ != text_.size()) {
            throw std::runtime_error("unexpected trailing JSON content");
        }
        return value;
    }

private:
    JsonValue parseValue() {
        skipWhitespace();
        if (pos_ >= text_.size()) {
            throw std::runtime_error("unexpected end of JSON");
        }
        const char ch = text_[pos_];
        if (ch == '{') {
            return parseObject();
        }
        if (ch == '[') {
            return parseArray();
        }
        if (ch == '"') {
            JsonValue value;
            value.type = JsonValue::Type::String;
            value.string_value = parseString();
            return value;
        }
        if (ch == 't') {
            expectLiteral("true");
            JsonValue value;
            value.type = JsonValue::Type::Bool;
            value.bool_value = true;
            return value;
        }
        if (ch == 'f') {
            expectLiteral("false");
            JsonValue value;
            value.type = JsonValue::Type::Bool;
            value.bool_value = false;
            return value;
        }
        if (ch == 'n') {
            expectLiteral("null");
            return {};
        }
        if (ch == '-' || std::isdigit(static_cast<unsigned char>(ch))) {
            JsonValue value;
            value.type = JsonValue::Type::Number;
            value.number_value = parseNumber();
            return value;
        }
        throw std::runtime_error("unexpected JSON token");
    }

    JsonValue parseObject() {
        JsonValue value;
        value.type = JsonValue::Type::Object;
        consume('{');
        skipWhitespace();
        if (tryConsume('}')) {
            return value;
        }
        while (true) {
            skipWhitespace();
            if (pos_ >= text_.size() || text_[pos_] != '"') {
                throw std::runtime_error("JSON object key must be a string");
            }
            const std::string key = parseString();
            skipWhitespace();
            consume(':');
            if (!value.object_items.emplace(key, parseValue()).second)
                throw std::runtime_error("duplicate JSON key: " + key);
            skipWhitespace();
            if (tryConsume('}')) {
                break;
            }
            consume(',');
        }
        return value;
    }

    JsonValue parseArray() {
        JsonValue value;
        value.type = JsonValue::Type::Array;
        consume('[');
        skipWhitespace();
        if (tryConsume(']')) {
            return value;
        }
        while (true) {
            value.array_items.push_back(parseValue());
            skipWhitespace();
            if (tryConsume(']')) {
                break;
            }
            consume(',');
        }
        return value;
    }

    std::string parseString() {
        consume('"');
        std::string out;
        while (pos_ < text_.size()) {
            const char ch = text_[pos_++];
            if (ch == '"') {
                return out;
            }
            if (ch != '\\') {
                out.push_back(ch);
                continue;
            }
            if (pos_ >= text_.size()) {
                throw std::runtime_error("unterminated JSON escape");
            }
            const char esc = text_[pos_++];
            switch (esc) {
            case '"':
                out.push_back('"');
                break;
            case '\\':
                out.push_back('\\');
                break;
            case '/':
                out.push_back('/');
                break;
            case 'b':
                out.push_back('\b');
                break;
            case 'f':
                out.push_back('\f');
                break;
            case 'n':
                out.push_back('\n');
                break;
            case 'r':
                out.push_back('\r');
                break;
            case 't':
                out.push_back('\t');
                break;
            default:
                throw std::runtime_error("unsupported JSON escape sequence");
            }
        }
        throw std::runtime_error("unterminated JSON string");
    }

    double parseNumber() {
        const char* begin = text_.c_str() + pos_;
        char* end = nullptr;
        const double value = std::strtod(begin, &end);
        if (end == begin) {
            throw std::runtime_error("failed to parse JSON number");
        }
        pos_ += static_cast<std::size_t>(end - begin);
        return value;
    }

    void expectLiteral(const char* literal) {
        const std::string expected(literal);
        if (text_.compare(pos_, expected.size(), expected) != 0) {
            throw std::runtime_error("invalid JSON literal");
        }
        pos_ += expected.size();
    }

    void skipWhitespace() {
        while (pos_ < text_.size() && std::isspace(static_cast<unsigned char>(text_[pos_]))) {
            ++pos_;
        }
    }

    bool tryConsume(char expected) {
        skipWhitespace();
        if (pos_ < text_.size() && text_[pos_] == expected) {
            ++pos_;
            return true;
        }
        return false;
    }

    void consume(char expected) {
        skipWhitespace();
        if (pos_ >= text_.size() || text_[pos_] != expected) {
            throw std::runtime_error(std::string("expected JSON token: ") + expected);
        }
        ++pos_;
    }

    std::string text_;
    std::size_t pos_ = 0;
};

std::string readTextFile(const std::filesystem::path& path) {
    std::ifstream in(path);
    if (!in) {
        throw std::runtime_error("failed to open case config: " + path.string());
    }
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

JsonValue parseJsonFile(const std::filesystem::path& path) {
    return JsonParser(readTextFile(path)).parse();
}

std::string lowerCopy(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

const JsonValue& requireObject(const JsonValue& value, const std::string& label) {
    if (value.type != JsonValue::Type::Object) {
        throw std::runtime_error(label + " must be an object");
    }
    return value;
}

const JsonValue& requireArray(const JsonValue& value, const std::string& label) {
    if (value.type != JsonValue::Type::Array) {
        throw std::runtime_error(label + " must be an array");
    }
    return value;
}

const JsonValue* findMember(const JsonValue& object, const std::string& key) {
    requireObject(object, "JSON value");
    const auto it = object.object_items.find(key);
    return it == object.object_items.end() ? nullptr : &it->second;
}

const JsonValue& requireMember(const JsonValue& object, const std::string& key, const std::string& label) {
    if (const JsonValue* value = findMember(object, key)) {
        return *value;
    }
    throw std::runtime_error(label + " requires field: " + key);
}

double jsonNumber(const JsonValue& value, const std::string& label) {
    if (value.type != JsonValue::Type::Number || !std::isfinite(value.number_value)) {
        throw std::runtime_error(label + " must be a finite number");
    }
    return value.number_value;
}

int jsonInt(const JsonValue& value, const std::string& label) {
    const double raw = jsonNumber(value, label);
    const double rounded = std::round(raw);
    if (std::abs(raw - rounded) > 1e-9 || rounded < std::numeric_limits<int>::min() ||
        rounded > std::numeric_limits<int>::max()) {
        throw std::runtime_error(label + " must be an integer");
    }
    return static_cast<int>(rounded);
}

bool jsonBool(const JsonValue& value, const std::string& label) {
    if (value.type != JsonValue::Type::Bool) {
        throw std::runtime_error(label + " must be a bool");
    }
    return value.bool_value;
}

std::string jsonString(const JsonValue& value, const std::string& label) {
    if (value.type != JsonValue::Type::String) {
        throw std::runtime_error(label + " must be a string");
    }
    return value.string_value;
}

Vec3 jsonVec3(const JsonValue& value, const std::string& label) {
    const JsonValue& array = requireArray(value, label);
    if (array.array_items.size() != 3) {
        throw std::runtime_error(label + " must have exactly three numbers");
    }
    return {
        jsonNumber(array.array_items[0], label + "[0]"),
        jsonNumber(array.array_items[1], label + "[1]"),
        jsonNumber(array.array_items[2], label + "[2]"),
    };
}

void setNumberIfPresent(const JsonValue& object, const std::string& key, double& target) {
    if (const JsonValue* value = findMember(object, key)) {
        target = jsonNumber(*value, key);
    }
}

void setIntIfPresent(const JsonValue& object, const std::string& key, int& target) {
    if (const JsonValue* value = findMember(object, key)) {
        target = jsonInt(*value, key);
    }
}

void setBoolIfPresent(const JsonValue& object, const std::string& key, bool& target) {
    if (const JsonValue* value = findMember(object, key)) {
        target = jsonBool(*value, key);
    }
}

void setStringIfPresent(const JsonValue& object, const std::string& key, std::string& target) {
    if (const JsonValue* value = findMember(object, key)) {
        target = jsonString(*value, key);
    }
}

void setVec3IfPresent(const JsonValue& object, const std::string& key, Vec3& target) {
    if (const JsonValue* value = findMember(object, key)) {
        target = jsonVec3(*value, key);
    }
}

SolverCase defaultCase() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = 0.01;
    cfg.t_end = 100.0;
    cfg.max_steps = 10000;
    cfg.current_velocity = {0.0, 0.0, 0.0};
    cfg.element_model = ElementModelKind::CenterlineLumped;
    cfg.integrator = IntegratorKind::SemiImplicitEuler;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.1;
    return cfg;
}

void printUsage(const char* program) {
    std::cout
        << "Usage: " << program << " [options]\n"
        << "\n"
        << "Options:\n"
        << "  --case-config PATH        Read nested JSON case configuration before CLI overrides\n"
        << "  --static-preview          Require static initialization and stop at frame zero\n"
        << "  --require-static          Refuse to run without static initialization\n"
        << "                            model.element=quadratic-rod selects the restricted C1 rod input\n"
        << "  --output PATH             Output directory\n"
        << "  --line-length VALUE       Line length in m\n"
        << "  --ds VALUE                Segment length in m\n"
        << "  --dt VALUE                Time step in s\n"
        << "  --t-end VALUE             Final time in s\n"
        << "  --max-steps VALUE         Maximum step count\n"
        << "  --history-interval VALUE  Write sampled history every N accepted steps; 0 disables history\n"
        << "  --axial-diagnostics       High precision history with nonlinear IMEX residual and energy\n"
        << "  --element-model VALUE      centerline-lumped, der-axial, or der-axial-bending; append -bilinear for adjustable compression\n"
        << "  --compression-ratio VALUE  Compressive EA / tensile EA (required for -bilinear variants)\n"
        << "  --integrator VALUE         Integrator: semi-implicit-euler or imex-axial\n"
        << "  --initial-geometry VALUE Initial geometry: horizontal-x or vertical-down\n"
        << "  --initial-tip-offset-x VALUE Initial tip x offset distributed linearly along the cable\n"
        << "  --initial-tip-offset-y VALUE Initial tip y offset distributed linearly along the cable\n"
        << "  --initial-tip-offset-z VALUE Initial tip z offset distributed linearly along the cable\n"
        << "  --current-x VALUE         Constant current x velocity in m/s\n"
        << "  --current-y VALUE         Constant current y velocity in m/s\n"
        << "  --current-z VALUE         Constant current z velocity in m/s\n"
        << "  --tow-x VALUE             Fixed tow point x position in m\n"
        << "  --tow-y VALUE             Fixed tow point y position in m\n"
        << "  --tow-z VALUE             Fixed tow point z position in m\n"
        << "  --boundary VALUE          Boundary: fixed or prescribed-motion\n"
        << "  --tow-motion VALUE        Tow motion: fixed, constant-velocity, sinusoidal, or csv\n"
        << "  --tow-csv PATH            CSV tow point trajectory with time,x,y,z and optional vx,vy,vz,ax,ay,az\n"
        << "  --topology VALUE          Topology: fixed-length or payout-retrieval\n"
        << "  --payout-speed VALUE      8A-1 prescribed payout speed in m/s; positive pays out\n"
        << "  --payout-speed-ramp T0 T1 SCALE0 SCALE1 Scale payout speed linearly over time\n"
        << "  --payout-initial-first-edge-length VALUE Initial fairlead partial-edge rest length in m\n"
        << "  --payout-min-first-edge-length VALUE Minimum fairlead partial-edge rest length in m\n"
        << "  --payout-event-substepping Refine time steps around node release/retrieval events\n"
        << "  --payout-event-step-safety VALUE Event step as a fraction of the first-edge axial wave time\n"
        << "  --payout-event-wave-periods VALUE Refined pre/post-event window in axial wave periods\n"
        << "  --payout-event-residual-smoothing Apply zero-net-force local event residual smoothing\n"
        << "  --payout-event-correction-periods VALUE Correction duration in nominal-edge round trips\n"
        << "  --payout-release-strain-rate-mapping Experimental moving-coordinate release velocity\n"
        << "  --consistent-mass        Use the linear-element consistent structural mass matrix\n"
        << "  --imex-axial-nonlinear    Iterate the end-step axial residual and tension-only active set\n"
        << "  --payout-material-transport Use ALE inlet velocity, transport inertia and consistent mass\n"
        << "  --tow-vx VALUE            Prescribed tow point x velocity in m/s\n"
        << "  --tow-vy VALUE            Prescribed tow point y velocity in m/s\n"
        << "  --tow-vz VALUE            Prescribed tow point z velocity in m/s\n"
        << "  --tow-amp-x VALUE         Sinusoidal tow point x amplitude in m\n"
        << "  --tow-amp-y VALUE         Sinusoidal tow point y amplitude in m\n"
        << "  --tow-amp-z VALUE         Sinusoidal tow point z amplitude in m\n"
        << "  --tow-frequency-hz VALUE  Sinusoidal tow point frequency in Hz\n"
        << "  --tow-phase VALUE         Sinusoidal tow point phase in rad\n"
        << "  --tow-connection VALUE    Tow connection: pinned or applied-bending-moment\n"
        << "  --tow-moment-x VALUE      Applied tow-end bending moment x component in N*m\n"
        << "  --tow-moment-y VALUE      Applied tow-end bending moment y component in N*m\n"
        << "  --tow-moment-z VALUE      Applied tow-end bending moment z component in N*m\n"
        << "  --seabed-z VALUE          Enable flat seabed at z=VALUE\n"
        << "  --seabed-grid PATH        Enable regular-grid seabed from text file\n"
        << "  --contact-geometry MODE   centerline (default) or surface (use cable diameter)\n"
        << "  --contact-basis MODE      per-node (default) or per-reference-length\n"
        << "  --contact-stiffness VALUE Per-node normal stiffness (N/m)\n"
        << "  --contact-damping VALUE   Per-node normal damping (N*s/m)\n"
        << "  --contact-stiffness-per-length VALUE Normal stiffness density (N/m^2)\n"
        << "  --contact-damping-per-length VALUE   Normal damping density (N*s/m^2)\n"
        << "  --seabed-friction         Enable seabed friction (unified coefficient 0.3 if all omitted)\n"
        << "  --seabed-friction-coefficient VALUE Legacy unified seabed friction coefficient\n"
        << "  --seabed-static-friction-coefficient VALUE Static seabed friction coefficient\n"
        << "  --seabed-dynamic-friction-coefficient VALUE Dynamic seabed friction coefficient\n"
        << "  --seabed-tangential-damping VALUE Tangential contact damping in N*s/m\n"
        << "  --seabed-friction-regularization-velocity VALUE Stick/slip velocity tolerance\n"
        << "  --nodal-force NODE FX FY FZ Add a constant force to a node in N; repeatable\n"
        << "  --nodal-force-ramp NODE FX FY FZ T0 T1 SCALE0 SCALE1 Add ramped nodal force\n"
        << "  --nodal-force-sine NODE FX FY FZ OFFSET AMP FREQ_HZ PHASE Add sinusoidal nodal force\n"
        << "  --distributed-force S0 S1 FX FY FZ Add force per length over arc-length interval in N/m; repeatable\n"
        << "  --distributed-force-ramp S0 S1 FX FY FZ T0 T1 SCALE0 SCALE1 Add ramped distributed force\n"
        << "  --distributed-force-sine S0 S1 FX FY FZ OFFSET AMP FREQ_HZ PHASE Add sinusoidal distributed force\n"
        << "  --spring-damper NODE AX AY AZ K C Add explicit node spring-damper to anchor; repeatable\n"
        << "  --spring-damper-ramp NODE AX AY AZ K C T0 T1 SCALE0 SCALE1 Add ramped spring-damper\n"
        << "  --spring-damper-sine NODE AX AY AZ K C OFFSET AMP FREQ_HZ PHASE Add sinusoidal spring-damper\n"
        << "  --spring-rest-length L Set the last spring's unloaded length in m (default 0)\n"
        << "  --compression VALUE       Axial compression mode: tension-only or linear\n"
        << "  --mass-per-length VALUE   Mass per length in kg/m\n"
        << "  --wet-weight VALUE        Wet weight per length in N/m\n"
        << "  --diameter VALUE          Cable diameter in m\n"
        << "  --ea VALUE                Axial stiffness EA in N\n"
        << "  --ei VALUE                Bending stiffness EI in N*m^2\n"
        << "  --cd-n VALUE              Normal drag coefficient\n"
        << "  --cd-t VALUE              Tangential drag coefficient\n"
        << "  --added-mass             Enable line added mass in the effective inertia matrix\n"
        << "  --ca-n VALUE             Normal added-mass coefficient\n"
        << "  --ca-t VALUE             Tangential added-mass coefficient\n"
        << "  --damping VALUE           Linear damping per length\n"
        << "  --help                    Show this help\n";
}

std::string requireValue(int& index, int argc, char** argv) {
    if (index + 1 >= argc) {
        throw std::runtime_error(std::string("missing value for ") + argv[index]);
    }
    ++index;
    return argv[index];
}

double parseDouble(int& index, int argc, char** argv) {
    const double value = std::stod(requireValue(index, argc, argv));
    if (!std::isfinite(value)) throw std::invalid_argument("expected a finite numeric argument");
    return value;
}

int parseInt(int& index, int argc, char** argv) {
    return std::stoi(requireValue(index, argc, argv));
}

LoadTimeFunction parseRampTimeFunction(int& index, int argc, char** argv) {
    LoadTimeFunction time_function;
    time_function.kind = LoadTimeFunctionKind::Ramp;
    time_function.ramp_t0 = parseDouble(index, argc, argv);
    time_function.ramp_t1 = parseDouble(index, argc, argv);
    time_function.ramp_start_scale = parseDouble(index, argc, argv);
    time_function.ramp_end_scale = parseDouble(index, argc, argv);
    return time_function;
}

LoadTimeFunction parseSinusoidalTimeFunction(int& index, int argc, char** argv) {
    LoadTimeFunction time_function;
    time_function.kind = LoadTimeFunctionKind::Sinusoidal;
    time_function.sinusoidal_offset = parseDouble(index, argc, argv);
    time_function.sinusoidal_amplitude = parseDouble(index, argc, argv);
    time_function.sinusoidal_frequency_hz = parseDouble(index, argc, argv);
    time_function.sinusoidal_phase = parseDouble(index, argc, argv);
    return time_function;
}

NodalForceSpec parseNodalForce(int& index, int argc, char** argv) {
    NodalForceSpec spec;
    spec.node = parseInt(index, argc, argv);
    spec.force.x = parseDouble(index, argc, argv);
    spec.force.y = parseDouble(index, argc, argv);
    spec.force.z = parseDouble(index, argc, argv);
    return spec;
}

NodalForceSpec parseNodalForceRamp(int& index, int argc, char** argv) {
    NodalForceSpec spec = parseNodalForce(index, argc, argv);
    spec.time_function = parseRampTimeFunction(index, argc, argv);
    return spec;
}

NodalForceSpec parseNodalForceSinusoidal(int& index, int argc, char** argv) {
    NodalForceSpec spec = parseNodalForce(index, argc, argv);
    spec.time_function = parseSinusoidalTimeFunction(index, argc, argv);
    return spec;
}

DistributedForceSpec parseDistributedForce(int& index, int argc, char** argv) {
    DistributedForceSpec spec;
    spec.s0 = parseDouble(index, argc, argv);
    spec.s1 = parseDouble(index, argc, argv);
    spec.force_per_length.x = parseDouble(index, argc, argv);
    spec.force_per_length.y = parseDouble(index, argc, argv);
    spec.force_per_length.z = parseDouble(index, argc, argv);
    return spec;
}

DistributedForceSpec parseDistributedForceRamp(int& index, int argc, char** argv) {
    DistributedForceSpec spec = parseDistributedForce(index, argc, argv);
    spec.time_function = parseRampTimeFunction(index, argc, argv);
    return spec;
}

DistributedForceSpec parseDistributedForceSinusoidal(int& index, int argc, char** argv) {
    DistributedForceSpec spec = parseDistributedForce(index, argc, argv);
    spec.time_function = parseSinusoidalTimeFunction(index, argc, argv);
    return spec;
}

SpringDamperSpec parseSpringDamper(int& index, int argc, char** argv) {
    SpringDamperSpec spec;
    spec.node = parseInt(index, argc, argv);
    spec.anchor.x = parseDouble(index, argc, argv);
    spec.anchor.y = parseDouble(index, argc, argv);
    spec.anchor.z = parseDouble(index, argc, argv);
    spec.stiffness = parseDouble(index, argc, argv);
    spec.damping = parseDouble(index, argc, argv);
    return spec;
}

SpringDamperSpec parseSpringDamperRamp(int& index, int argc, char** argv) {
    SpringDamperSpec spec = parseSpringDamper(index, argc, argv);
    spec.time_function = parseRampTimeFunction(index, argc, argv);
    return spec;
}

SpringDamperSpec parseSpringDamperSinusoidal(int& index, int argc, char** argv) {
    SpringDamperSpec spec = parseSpringDamper(index, argc, argv);
    spec.time_function = parseSinusoidalTimeFunction(index, argc, argv);
    return spec;
}

InitialGeometryKind parseInitialGeometry(const std::string& value) {
    if (value == "horizontal-x") {
        return InitialGeometryKind::HorizontalX;
    }
    if (value == "vertical-down") {
        return InitialGeometryKind::VerticalDown;
    }
    if (value == "polyline") return InitialGeometryKind::Polyline;
    throw std::runtime_error("initial geometry must be horizontal-x, vertical-down or polyline");
}

bool bilinearElement(const std::string& name) {
    return name.size() > 9 && name.compare(name.size()-9,9,"-bilinear")==0;
}

ElementModelKind parseElementModel(const std::string& name, RunOptions& options) {
    options.bilinear_element=bilinearElement(name);
    const auto value=options.bilinear_element?name.substr(0,name.size()-9):name;
    if (value == "centerline-lumped") {
        return ElementModelKind::CenterlineLumped;
    }
    if (value == "der-axial") {
        return ElementModelKind::DerAxial;
    }
    if (value == "der-axial-bending") {
        return ElementModelKind::DerAxialBending;
    }
    throw std::runtime_error("element model must be centerline-lumped, der-axial, or der-axial-bending");
}

IntegratorKind parseIntegrator(const std::string& value) {
    if (value == "semi-implicit-euler") {
        return IntegratorKind::SemiImplicitEuler;
    }
    if (value == "imex-axial") {
        return IntegratorKind::ImexAxial;
    }
    throw std::runtime_error("integrator must be semi-implicit-euler or imex-axial");
}

CompressionMode parseCompression(const std::string& value) {
    if (value == "tension-only") {
        return CompressionMode::TensionOnly;
    }
    if (value == "linear" || value == "linear-compression") {
        return CompressionMode::LinearCompressionAllowed;
    }
    throw std::runtime_error("compression must be tension-only or linear");
}

BoundaryConditionKind parseBoundary(const std::string& value) {
    if (value == "fixed") {
        return BoundaryConditionKind::FixedPoint;
    }
    if (value == "prescribed-motion") {
        return BoundaryConditionKind::PrescribedMotion;
    }
    throw std::runtime_error("boundary must be fixed or prescribed-motion");
}

TopologyMode parseTopology(const std::string& value) {
    if (value == "fixed-length") {
        return TopologyMode::FixedLength;
    }
    if (value == "payout-retrieval") {
        return TopologyMode::PayoutRetrieval;
    }
    throw std::runtime_error("topology must be fixed-length or payout-retrieval");
}

TowPointMotionKind parseTowPointMotion(const std::string& value) {
    if (value == "fixed") {
        return TowPointMotionKind::Fixed;
    }
    if (value == "constant-velocity") {
        return TowPointMotionKind::ConstantVelocity;
    }
    if (value == "sinusoidal") {
        return TowPointMotionKind::Sinusoidal;
    }
    if (value == "csv" || value == "table") {
        return TowPointMotionKind::Table;
    }
    if (value == "platform-pose") return TowPointMotionKind::PlatformPose;
    throw std::runtime_error("tow motion must be fixed, constant-velocity, sinusoidal, csv, or platform-pose");
}

TowConnectionKind parseTowConnection(const std::string& value) {
    if (value == "pinned") {
        return TowConnectionKind::Pinned;
    }
    if (value == "applied-bending-moment") {
        return TowConnectionKind::AppliedBendingMoment;
    }
    throw std::runtime_error("tow connection must be pinned or applied-bending-moment");
}

void validateLoadTimeFunction(const LoadTimeFunction& time_function, const std::string& label) {
    switch (time_function.kind) {
    case LoadTimeFunctionKind::PiecewiseLinear:
        validateTimeTable(time_function.points);
        break;
    case LoadTimeFunctionKind::Constant:
        break;
    case LoadTimeFunctionKind::Ramp:
        if (time_function.ramp_t1 <= time_function.ramp_t0) {
            throw std::runtime_error(label + " ramp time function requires T1 > T0");
        }
        break;
    case LoadTimeFunctionKind::Sinusoidal:
        if (time_function.sinusoidal_frequency_hz < 0.0) {
            throw std::runtime_error(label + " sinusoidal frequency must be non-negative");
        }
        break;
    }
}

std::string configPathString(const std::filesystem::path& config_path, const JsonValue& value, const std::string& label) {
    const std::string raw = jsonString(value, label);
    if (raw.empty()) {
        return raw;
    }
    const std::filesystem::path path(raw);
    if (path.is_absolute()) {
        return path.string();
    }
    return (config_path.parent_path() / path).lexically_normal().string();
}

LoadTimeFunction parseLoadTimeFunctionJson(const JsonValue* value,bool payout=false) {
    LoadTimeFunction time_function;
    if (value == nullptr || value->type == JsonValue::Type::Null) {
        return time_function;
    }
    requireObject(*value, "time_function");
    const std::string kind = lowerCopy(jsonString(requireMember(*value, "kind", "time_function"), "time_function.kind"));
    if (kind == "constant") {
        time_function.kind = LoadTimeFunctionKind::Constant;
        if (const JsonValue* scale = findMember(*value, "scale")) {
            time_function.constant_scale = jsonNumber(*scale, "time_function.scale");
        }
        if (const JsonValue* scale = findMember(*value, "constant_scale")) {
            time_function.constant_scale = jsonNumber(*scale, "time_function.constant_scale");
        }
    } else if (kind == "ramp") {
        time_function.kind = LoadTimeFunctionKind::Ramp;
        time_function.ramp_t0 = jsonNumber(requireMember(*value, "t0", "time_function"), "time_function.t0");
        time_function.ramp_t1 = jsonNumber(requireMember(*value, "t1", "time_function"), "time_function.t1");
        time_function.ramp_start_scale =
            jsonNumber(requireMember(*value, "start_scale", "time_function"), "time_function.start_scale");
        time_function.ramp_end_scale =
            jsonNumber(requireMember(*value, "end_scale", "time_function"), "time_function.end_scale");
    } else if (payout && kind=="piecewise-linear") {
        time_function.kind=LoadTimeFunctionKind::PiecewiseLinear;
        const auto& points=requireArray(requireMember(*value,"points","speed_time_function"),"points");
        for (const auto& point:points.array_items) {
            const auto& pair=requireArray(point,"[time,scale]").array_items;
            if (pair.size()!=2) throw std::runtime_error("each speed point must be [time,scale]");
            time_function.points.push_back({jsonNumber(pair[0],"time"),jsonNumber(pair[1],"scale")});
        }
        validateTimeTable(time_function.points);
    } else if (kind == "sinusoidal" || kind == "sine") {
        time_function.kind = LoadTimeFunctionKind::Sinusoidal;
        time_function.sinusoidal_offset =
            jsonNumber(requireMember(*value, "offset", "time_function"), "time_function.offset");
        time_function.sinusoidal_amplitude =
            jsonNumber(requireMember(*value, "amplitude", "time_function"), "time_function.amplitude");
        time_function.sinusoidal_frequency_hz =
            jsonNumber(requireMember(*value, "frequency_hz", "time_function"), "time_function.frequency_hz");
        time_function.sinusoidal_phase =
            jsonNumber(requireMember(*value, "phase", "time_function"), "time_function.phase");
    } else {
        throw std::runtime_error("unsupported load time function kind: " + kind);
    }
    return time_function;
}

NodalForceSpec parseNodalForceJson(const JsonValue& value) {
    requireObject(value, "nodal force");
    NodalForceSpec spec;
    spec.node = jsonInt(requireMember(value, "node", "nodal force"), "nodal force.node");
    spec.force = jsonVec3(requireMember(value, "force", "nodal force"), "nodal force.force");
    spec.time_function = parseLoadTimeFunctionJson(findMember(value, "time_function"));
    return spec;
}

DistributedForceSpec parseDistributedForceJson(const JsonValue& value) {
    requireObject(value, "distributed force");
    DistributedForceSpec spec;
    spec.s0 = jsonNumber(requireMember(value, "s0", "distributed force"), "distributed force.s0");
    if (const JsonValue* reference = findMember(value, "reference")) {
        const auto name = jsonString(*reference, "distributed force.reference");
        if (name == "material") spec.reference = DistributedForceReference::Material;
        else if (name != "fairlead")
            throw std::runtime_error("distributed force.reference must be fairlead or material");
    }
    spec.s1 = jsonNumber(requireMember(value, "s1", "distributed force"), "distributed force.s1");
    spec.force_per_length =
        jsonVec3(requireMember(value, "force_per_length", "distributed force"), "distributed force.force_per_length");
    spec.time_function = parseLoadTimeFunctionJson(findMember(value, "time_function"));
    return spec;
}

SpringDamperSpec parseSpringDamperJson(const JsonValue& value) {
    requireObject(value, "spring damper");
    SpringDamperSpec spec;
    spec.node = jsonInt(requireMember(value, "node", "spring damper"), "spring damper.node");
    spec.anchor = jsonVec3(requireMember(value, "anchor", "spring damper"), "spring damper.anchor");
    if (const JsonValue* anchor_velocity = findMember(value, "anchor_velocity")) {
        spec.anchor_velocity = jsonVec3(*anchor_velocity, "spring damper.anchor_velocity");
    }
    spec.stiffness = jsonNumber(requireMember(value, "stiffness", "spring damper"), "spring damper.stiffness");
    spec.damping = jsonNumber(requireMember(value, "damping", "spring damper"), "spring damper.damping");
    if (const auto* length = findMember(value, "rest_length")) {
        spec.rest_length = jsonNumber(*length, "spring damper.rest_length");
    }
    spec.time_function = parseLoadTimeFunctionJson(findMember(value, "time_function"));
    return spec;
}

std::shared_ptr<const AxialForceCurve> readAxialCurve(const JsonValue& value) {
    if (jsonString(requireMember(value,"kind","line.EA"),"line.EA.kind") != "force-strain-table-v1")
        throw std::runtime_error("line.EA.kind must be force-strain-table-v1");
    const auto& rows = requireArray(requireMember(value,"points","line.EA"),"line.EA.points").array_items;
    if (value.object_items.size() != 2) throw std::runtime_error("line.EA only accepts kind and points");
    if (rows.size() < 2 || rows.size() > AxialForceCurve::max_points)
        throw std::runtime_error("line.EA requires 2 to 256 points");
    std::vector<ForceStrainPoint> points;
    points.reserve(rows.size());
    for (const auto& row : rows) {
        const auto label = "line.EA point " + std::to_string(points.size()+1);
        if (requireObject(row,label).object_items.size() != 2)
            throw std::runtime_error(label + " requires only strain and force_N");
        points.push_back({jsonNumber(requireMember(row,"strain",label), label+".strain"),
                          jsonNumber(requireMember(row,"force_N",label), label+".force_N")});
    }
    return std::make_shared<const AxialForceCurve>(points);
}

void readLineProperties(const JsonValue& input, LineProperty& p, bool profile) {
    static const std::map<std::string,double LineProperty::*> fields = {
        {"mass_per_length", &LineProperty::mass_per_length},
        {"wet_weight_per_length", &LineProperty::wet_weight_per_length},
        {"diameter", &LineProperty::diameter},
        {"EA", &LineProperty::EA},
        {"EI", &LineProperty::EI},
        {"Cd_n", &LineProperty::Cd_n},
        {"Cd_t", &LineProperty::Cd_t},
        {"Ca_n", &LineProperty::Ca_n},
        {"Ca_t", &LineProperty::Ca_t},
        {"damping_per_length", &LineProperty::damping_per_length},
    };
    for (const auto& item : requireObject(input,"line properties").object_items) {
        if (item.first == "EA") {
            if (item.second.type == JsonValue::Type::Object) {
                p.axial_curve = readAxialCurve(item.second);
                p.EA = 0.;
                continue;
            }
            p.axial_curve.reset();
        }
        const auto it = fields.find(item.first);
        if (it != fields.end()) p.*(it->second) = jsonNumber(item.second,item.first);
        else if (profile && item.first != "name")
            throw std::runtime_error("unsupported material field: " + item.first);
    }
}

void readLineSections(const JsonValue& line, SolverCase& cfg) {
    const auto* materials = findMember(line,"materials");
    const auto* sections = findMember(line,"sections");
    if (!materials && !sections) return;
    if (!materials || !sections) throw std::runtime_error("line.materials and line.sections must be supplied together");
    for (const auto& row : requireArray(*materials,"line.materials").array_items) {
        const auto name = jsonString(requireMember(row,"name","material"),"material name");
        if (name.empty() || name.find_first_not_of(" ")==std::string::npos ||
            std::any_of(name.begin(),name.end(),[](unsigned char ch){return ch<32;}))
            throw std::runtime_error("invalid material name");
        auto p = cfg.line;
        try {
            readLineProperties(row,p,true);
        } catch (const std::exception& ex) {
            throw std::runtime_error("material " + name + ": " + ex.what());
        }
        if (!cfg.materials.emplace(name,p).second) throw std::runtime_error("duplicate material name: " + name);
    }
    for (const auto& row : requireArray(*sections,"line.sections").array_items) {
        if (requireObject(row,"section").object_items.size()!=2)
            throw std::runtime_error("each section requires only end and material");
        cfg.sections.push_back({jsonNumber(requireMember(row,"end","section"),"section.end"),
            jsonString(requireMember(row,"material","section"),"section.material")});
    }
    if (cfg.materials.empty() || cfg.sections.empty()) throw std::runtime_error("empty material sections");
}

ContactGeometry parseContactGeometry(const std::string& value) {
    if (value == "centerline") return ContactGeometry::Centerline;
    if (value == "surface") return ContactGeometry::Surface;
    throw std::invalid_argument("contact.normal.geometry must be centerline or surface");
}

ContactNormalBasis parseContactBasis(const std::string& basis) {
    if (basis == "per-node") return ContactNormalBasis::PerNode;
    if (basis == "per-reference-length") return ContactNormalBasis::PerReferenceLength;
    throw std::invalid_argument("contact.normal.basis must be per-node or per-reference-length");
}

void validateContactBasis(const RunOptions& options) {
    const auto& cfg = options.cfg;
    const bool density = cfg.contact_normal_basis == ContactNormalBasis::PerReferenceLength;
    if (density ? options.per_node_contact_fields : options.per_length_contact_fields)
        throw std::invalid_argument("contact.normal fields do not match basis; cannot mix node and length units");
    if (density && (!(cfg.contact_stiffness > 0.) || !std::isfinite(cfg.contact_stiffness) ||
                    !std::isfinite(cfg.contact_damping) || cfg.contact_damping < 0.))
        throw std::invalid_argument("contact.normal requires finite stiffness_per_length > 0 and damping_per_length >= 0");
}

void applyCaseConfig(const std::filesystem::path& config_path, const JsonValue& root, RunOptions& options,bool readModel=true) {
    requireObject(root, "case config root");

    if (const auto* init = findMember(root, "initialization")) {
        auto& settings = options.cfg.initialization;
        settings = {};
        const auto& fields = requireObject(*init, "initialization").object_items;
        const auto mode = jsonString(requireMember(*init, "mode", "initialization"), "initialization.mode");
        if (mode != "given" && mode != "static" && mode != "static-still-water")
            throw std::invalid_argument("initialization.mode must be given, static or static-still-water");
        settings.enabled = mode != "given";
        settings.still_water = mode == "static-still-water";
        for (const auto& field : fields) {
            if (field.first == "mode") continue;
            if (!settings.enabled || (field.first != "max_iterations" && field.first != "force_tolerance_N"
                                      && field.first != "position_tolerance_m"))
                throw std::invalid_argument("unsupported initialization field: " + field.first);
        }
        setIntIfPresent(*init, "max_iterations", settings.max_iterations);
        setNumberIfPresent(*init, "force_tolerance_N", settings.force_tolerance_N);
        setNumberIfPresent(*init, "position_tolerance_m", settings.position_tolerance_m);
    }

    if (const JsonValue* time = findMember(root, "time")) {
        requireObject(*time, "time");
        setNumberIfPresent(*time, "dt", options.cfg.dt);
        setNumberIfPresent(*time, "t_end", options.cfg.t_end);
        if (const JsonValue* max_steps = findMember(*time, "max_steps")) {
            if (max_steps->type != JsonValue::Type::Null) {
                options.cfg.max_steps = jsonInt(*max_steps, "time.max_steps");
                options.max_steps_provided = true;
            }
        }
        setIntIfPresent(*time, "history_interval", options.history_interval);
    }

    if (const JsonValue* model = readModel?findMember(root, "model"):nullptr) {
        requireObject(*model, "model");
        if(findMember(*model,"axial_strain"))throw std::invalid_argument("model.axial_strain is only supported for quadratic rods");
        setBoolIfPresent(*model, "consistent_mass_enabled", options.cfg.consistent_mass_enabled);
        if (const auto* mass = findMember(*model, "mass_discretization")) {
            const auto value = jsonString(*mass, "model.mass_discretization");
            if (value == "lumped") options.cfg.mass_discretization = MassDiscretization::Lumped;
            else if (value == "consistent") options.cfg.mass_discretization = MassDiscretization::Consistent;
            else throw std::invalid_argument("model.mass_discretization must be lumped or consistent");
            if (findMember(*model, "consistent_mass_enabled"))
                throw std::invalid_argument("specify only one mass discretization option");
        }
        setBoolIfPresent(*model, "imex_axial_nonlinear_enabled", options.cfg.imex_axial_nonlinear_enabled);
        if (const JsonValue* element = findMember(*model, "element")) {
            options.cfg.element_model = parseElementModel(jsonString(*element, "model.element"),options);
        }
        if (const JsonValue* integrator = findMember(*model, "integrator")) {
            options.cfg.integrator = parseIntegrator(jsonString(*integrator, "model.integrator"));
        }
        if (const JsonValue* compression = findMember(*model, "compression")) {
            options.legacy_compression_set = true;
            options.cfg.compression = parseCompression(jsonString(*compression, "model.compression"));
        }
        if (const auto* ratio=findMember(*model,"compression_ratio"))
            options.cfg.compression_ratio=jsonNumber(*ratio,"model.compression_ratio");
    }

    if (const JsonValue* geometry = findMember(root, "geometry")) {
        requireObject(*geometry, "geometry");
        setNumberIfPresent(*geometry, "line_length", options.cfg.line_length);
        setNumberIfPresent(*geometry, "ds", options.cfg.ds);
        if (const JsonValue* initial = findMember(*geometry, "initial")) {
            requireObject(*initial, "geometry.initial");
            if (const JsonValue* kind = findMember(*initial, "kind")) {
                options.cfg.initial_geometry = parseInitialGeometry(jsonString(*kind, "geometry.initial.kind"));
            }
            if (options.cfg.initial_geometry == InitialGeometryKind::Polyline) {
                requireMember(*geometry, "line_length", "geometry");
                requireMember(*geometry, "ds", "geometry");
                if (findMember(*initial, "tip_offset"))
                    throw std::runtime_error("polyline cannot have tip_offset");
                const auto mode = jsonString(requireMember(*initial, "rest_mode", "geometry.initial"), "rest_mode");
                if (mode != "unstrained" && mode != "specified")
                    throw std::runtime_error("polyline rest_mode must be unstrained or specified");
                options.cfg.initial_unstrained = mode == "unstrained";
                const auto& rows = requireArray(requireMember(*initial, "positions", "geometry.initial"),
                                                "geometry.initial.positions").array_items;
                for (const auto& row : rows)
                    options.cfg.initial_positions.push_back(jsonVec3(row, "geometry.initial.positions[]"));
                if (const auto* lengths = findMember(*initial, "rest_lengths")) {
                    const auto& edges = requireArray(*lengths, "geometry.initial.rest_lengths").array_items;
                    if (options.cfg.initial_unstrained || edges.size() + 1 != rows.size())
                        throw std::runtime_error("rest_lengths requires specified mode and one length per edge");
                    for (const auto& edge : edges)
                        options.cfg.initial_rest_lengths.push_back(jsonNumber(edge, "geometry.initial.rest_lengths[]"));
                }
            } else if (findMember(*initial, "positions") || findMember(*initial, "rest_mode") ||
                       findMember(*initial, "rest_lengths")) {
                throw std::runtime_error("line positions and rest_mode require polyline geometry");
            }
            setVec3IfPresent(*initial, "tip_offset", options.cfg.initial_tip_offset);
        }
    }

    if (const JsonValue* boundary = findMember(root, "boundary")) {
        requireObject(*boundary, "boundary");
        if (const JsonValue* kind = findMember(*boundary, "kind")) {
            options.cfg.boundary = parseBoundary(jsonString(*kind, "boundary.kind"));
        }
        if (const JsonValue* tow_point = findMember(*boundary, "tow_point")) {
            requireObject(*tow_point, "boundary.tow_point");
            setVec3IfPresent(*tow_point, "position", options.cfg.tow_point_position);
            setVec3IfPresent(*tow_point, "velocity", options.cfg.tow_point_velocity);
            if (const JsonValue* motion = findMember(*tow_point, "motion")) {
                requireObject(*motion, "boundary.tow_point.motion");
                if (const JsonValue* kind = findMember(*motion, "kind")) {
                    options.cfg.tow_point_motion = parseTowPointMotion(jsonString(*kind, "tow point motion kind"));
                    if (options.cfg.tow_point_motion != TowPointMotionKind::Fixed) {
                        options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
                    }
                }
                if (options.cfg.tow_point_motion==TowPointMotionKind::PlatformPose) {
                    if (findMember(*tow_point,"position") || findMember(*tow_point,"velocity") ||
                        (findMember(*boundary,"kind") && parseBoundary(jsonString(*findMember(*boundary,"kind"),"boundary.kind"))!=BoundaryConditionKind::PrescribedMotion))
                        throw std::runtime_error("platform-pose supplies the tow point position and velocity and requires prescribed motion");
                    for (const auto* key:{"velocity","amplitude","frequency_hz","phase","csv"})
                        if (findMember(*motion,key)) throw std::runtime_error("platform-pose conflicts with motion."+std::string(key));
                    options.cfg.fairlead_offset_body=jsonVec3(requireMember(*motion,"offset_body","platform-pose"),"offset_body");
                    const auto& samples=requireArray(requireMember(*motion,"samples","platform-pose"),"samples");
                    for (const auto& s:samples.array_items) {
                        options.cfg.platform_pose_samples.push_back({
                            jsonNumber(requireMember(s,"time","platform sample"),"time"),
                            jsonVec3(requireMember(s,"position","platform sample"),"position"),
                            jsonVec3(requireMember(s,"rpy_rad","platform sample"),"rpy_rad")});
                    }
                } else if (findMember(*motion,"samples") || findMember(*motion,"offset_body")) {
                    throw std::runtime_error("motion.samples and offset_body require platform-pose");
                }
                setVec3IfPresent(*motion, "velocity", options.cfg.tow_point_velocity);
                setVec3IfPresent(*motion, "amplitude", options.cfg.tow_point_motion_amplitude);
                setNumberIfPresent(*motion, "frequency_hz", options.cfg.tow_point_motion_frequency_hz);
                setNumberIfPresent(*motion, "phase", options.cfg.tow_point_motion_phase);
                if (const JsonValue* csv = findMember(*motion, "csv")) {
                    options.cfg.tow_point_motion_csv = configPathString(config_path, *csv, "tow point motion csv");
                    options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
                    options.cfg.tow_point_motion = TowPointMotionKind::Table;
                }
            }
        }
    }

    if (const JsonValue* topology = findMember(root, "topology")) {
        requireObject(*topology, "topology");
        if (const JsonValue* kind = findMember(*topology, "kind")) {
            options.cfg.topology = parseTopology(jsonString(*kind, "topology.kind"));
        }
        if (const JsonValue* payout = findMember(*topology, "payout_retrieval")) {
            requireObject(*payout, "topology.payout_retrieval");
            setNumberIfPresent(*payout, "speed", options.cfg.payout_speed);
            setNumberIfPresent(*payout, "initial_first_edge_length", options.cfg.payout_initial_first_edge_length);
            setNumberIfPresent(*payout, "min_first_edge_length", options.cfg.payout_min_first_edge_length);
            setBoolIfPresent(
                *payout,
                "event_substepping_enabled",
                options.cfg.payout_event_substepping_enabled);
            setNumberIfPresent(
                *payout,
                "event_step_safety_factor",
                options.cfg.payout_event_step_safety_factor);
            setNumberIfPresent(
                *payout,
                "event_refinement_wave_periods",
                options.cfg.payout_event_refinement_wave_periods);
            setBoolIfPresent(
                *payout,
                "event_residual_smoothing_enabled",
                options.cfg.payout_event_residual_smoothing_enabled);
            setNumberIfPresent(
                *payout,
                "event_residual_smoothing_periods",
                options.cfg.payout_event_residual_smoothing_periods);
            setBoolIfPresent(
                *payout,
                "release_strain_rate_mapping_enabled",
                options.cfg.payout_release_strain_rate_mapping_enabled);
            setBoolIfPresent(*payout, "material_transport_enabled", options.cfg.payout_material_transport_enabled);
            setBoolIfPresent(*payout, "bidirectional_transport_enabled", options.cfg.bidirectional_transport_enabled);
            setBoolIfPresent(*payout, "water_collinear_events_enabled", options.cfg.water_collinear_events_enabled);
            if (const auto* limit=findMember(*payout,"event_bending_energy_limit_j"))
                options.cfg.event_bending_energy_limit_j=jsonNumber(*limit,"event_bending_energy_limit_j");
            setBoolIfPresent(*payout, "water_bent_release_enabled", options.cfg.water_bent_release_enabled);
            if (const auto* trial=findMember(*payout,"water_retrieval_trial")) {
                requireObject(*trial,"water_retrieval_trial");
                auto& w=options.cfg.water_retrieval_trial;
                w.enabled=true;
                setBoolIfPresent(*trial,"enabled",w.enabled);
                if (w.enabled) {
                    auto required=[&](const char* key) {
                        return jsonNumber(requireMember(*trial,key,"water_retrieval_trial"),key);
                    };
                    w.max_relative_tension_change=required("max_relative_tension_change");
                    w.max_kinetic_energy_change_j=required("max_kinetic_energy_change_j");
                }
            }
            if (const auto* mesh = findMember(*payout, "fairlead_mesh")) {
                requireObject(*mesh, "fairlead_mesh");
                auto& m = options.cfg.fairlead_mesh;
                m.enabled = true;
                setBoolIfPresent(*mesh, "enabled", m.enabled);
                if (m.enabled) {
                    m.near_ds = jsonNumber(requireMember(*mesh, "near_ds", "fairlead_mesh"), "near_ds");
                    m.radius = jsonNumber(requireMember(*mesh, "radius", "fairlead_mesh"), "radius");
                }
            }
            if (const auto* control = findMember(*payout, "tension_control")) {
                requireObject(*control, "tension_control");
                auto& c = options.cfg.tension_control;
                c.enabled = true;
                setBoolIfPresent(*control, "enabled", c.enabled);
                if (c.enabled) {
                    auto required = [&](const char* key) {
                        return jsonNumber(requireMember(*control, key, "tension_control"), key);
                    };
                    c.target = required("target");
                    setNumberIfPresent(*control, "kp", c.kp);
                    setNumberIfPresent(*control, "ki", c.ki);
                    setNumberIfPresent(*control, "period", c.period);
                    setNumberIfPresent(*control, "filter_time", c.filter_time);
                    setNumberIfPresent(*control, "deadband", c.deadband);
                    c.max_speed = required("max_speed");
                    c.max_acceleration = required("max_acceleration");
                    c.min_length = required("min_length");
                    c.max_length = required("max_length");
                    options.cfg.bidirectional_transport_enabled = true;
                    options.cfg.payout_material_transport_enabled = true;
                }
            }
            if (const auto* policy = findMember(*payout, "retrieval_merge_policy")) {
                const auto name = jsonString(*policy, "topology.payout_retrieval.retrieval_merge_policy");
                if (name == "adaptive-arc") options.cfg.retrieval_merge_policy = RetrievalMergePolicy::AdaptiveArc;
                else if (name == "direct") options.cfg.retrieval_merge_policy = RetrievalMergePolicy::Direct;
                else if (name == "direct-2deg") options.cfg.retrieval_merge_policy = RetrievalMergePolicy::DirectTwoDegrees;
                else throw std::runtime_error("retrieval_merge_policy must be direct, direct-2deg or adaptive-arc: " + name);
            }
            if (const auto* policy = findMember(*payout, "release_split_policy")) {
                const auto name = jsonString(*policy, "topology.payout_retrieval.release_split_policy");
                if (name == "load-balanced") options.cfg.release_split_policy = ReleaseSplitPolicy::LoadBalanced;
                else if (name == "equal-tension") options.cfg.release_split_policy = ReleaseSplitPolicy::EqualTension;
                else throw std::runtime_error("release_split_policy must be equal-tension or load-balanced: " + name);
            }
            options.cfg.payout_speed_time_function =
                parseLoadTimeFunctionJson(findMember(*payout, "speed_time_function"),true);
            if (options.cfg.payout_event_residual_smoothing_enabled ||
                options.cfg.payout_release_strain_rate_mapping_enabled ||
                options.cfg.payout_material_transport_enabled) {
                options.cfg.payout_event_substepping_enabled = true;
            }
            if (options.cfg.payout_speed != 0.0 ||
                options.cfg.payout_initial_first_edge_length > 0.0 ||
                options.cfg.payout_min_first_edge_length > 0.0 ||
                options.cfg.payout_event_substepping_enabled) {
                options.cfg.topology = TopologyMode::PayoutRetrieval;
            }
        }
    }

    if (const JsonValue* environment = findMember(root, "environment")) {
        requireObject(*environment, "environment");
        if (const JsonValue* water = findMember(*environment, "water")) {
            requireObject(*water, "environment.water");
            setNumberIfPresent(*water, "rho", options.cfg.rho_water);
            if (const JsonValue* current = findMember(*water, "current")) {
                requireObject(*current, "environment.water.current");
                if (const JsonValue* kind = findMember(*current, "kind")) {
                    const std::string current_kind = lowerCopy(jsonString(*kind, "environment.water.current.kind"));
                    if (current_kind != "constant" && current_kind != "still") {
                        throw std::runtime_error("only constant current is implemented by run_case");
                    }
                }
                setVec3IfPresent(*current, "velocity", options.cfg.current_velocity);
            }
        }
        if (const JsonValue* seabed = findMember(*environment, "seabed")) {
            requireObject(*seabed, "environment.seabed");
            setBoolIfPresent(*seabed, "enabled", options.cfg.seabed_enabled);
            if (const JsonValue* z = findMember(*seabed, "z")) {
                if (z->type != JsonValue::Type::Null) {
                    options.cfg.seabed_z = jsonNumber(*z, "environment.seabed.z");
                }
            }
            if (const JsonValue* grid_path = findMember(*seabed, "grid_path")) {
                options.cfg.seabed_grid_path = configPathString(config_path, *grid_path, "environment.seabed.grid_path");
                if (!options.cfg.seabed_grid_path.empty()) {
                    options.cfg.seabed_enabled = true;
                }
            }
        }
    }

    if (const JsonValue* line = findMember(root, "line")) {
        requireObject(*line, "line");
        readLineProperties(*line, options.cfg.line, false);
        options.diameter_provided |= findMember(*line, "diameter") != nullptr;
        setBoolIfPresent(*line, "added_mass_enabled", options.cfg.line.added_mass_enabled);
    }

    if (const JsonValue* contact = findMember(root, "contact")) {
        requireObject(*contact, "contact");
        if (const JsonValue* normal = findMember(*contact, "normal")) {
            requireObject(*normal, "contact.normal");
            if (const auto* geometry = findMember(*normal, "geometry"))
                options.cfg.contact_geometry = parseContactGeometry(jsonString(*geometry, "contact.normal.geometry"));
            std::string basis = "per-node";
            setStringIfPresent(*normal, "basis", basis);
            options.cfg.contact_normal_basis = parseContactBasis(basis);
            options.per_node_contact_fields |= findMember(*normal, "stiffness") || findMember(*normal, "damping");
            options.per_length_contact_fields |= findMember(*normal, "stiffness_per_length") || findMember(*normal, "damping_per_length");
            setNumberIfPresent(*normal, "stiffness", options.cfg.contact_stiffness);
            setNumberIfPresent(*normal, "damping", options.cfg.contact_damping);
            setNumberIfPresent(*normal, "stiffness_per_length", options.cfg.contact_stiffness);
            setNumberIfPresent(*normal, "damping_per_length", options.cfg.contact_damping);
            validateContactBasis(options);
        }
        if (const JsonValue* friction = findMember(*contact, "friction")) {
            requireObject(*friction, "contact.friction");
            setBoolIfPresent(*friction, "enabled", options.cfg.seabed_friction_enabled);
            if (findMember(*friction, "legacy_coefficient") || findMember(*friction, "static_coefficient") ||
                findMember(*friction, "dynamic_coefficient")) options.friction_coefficient_provided = true;
            setNumberIfPresent(*friction, "legacy_coefficient", options.cfg.seabed_friction_coefficient);
            setNumberIfPresent(*friction, "static_coefficient", options.cfg.seabed_static_friction_coefficient);
            setNumberIfPresent(*friction, "dynamic_coefficient", options.cfg.seabed_dynamic_friction_coefficient);
            setNumberIfPresent(*friction, "tangential_damping", options.cfg.seabed_tangential_damping);
            setNumberIfPresent(*friction, "regularization_velocity", options.cfg.seabed_friction_regularization_velocity);
        }
    }

    if (const JsonValue* tow_connection = findMember(root, "tow_connection")) {
        requireObject(*tow_connection, "tow_connection");
        if (const JsonValue* kind = findMember(*tow_connection, "kind")) {
            options.cfg.tow_connection = parseTowConnection(jsonString(*kind, "tow_connection.kind"));
        }
        setVec3IfPresent(*tow_connection, "applied_moment", options.cfg.tow_applied_moment);
    }

    if (const JsonValue* loads = findMember(root, "loads")) {
        requireObject(*loads, "loads");
        if (const JsonValue* nodal_forces = findMember(*loads, "nodal_forces")) {
            options.cfg.nodal_forces.clear();
            for (const JsonValue& item : requireArray(*nodal_forces, "loads.nodal_forces").array_items) {
                options.cfg.nodal_forces.push_back(parseNodalForceJson(item));
            }
        }
        if (const JsonValue* distributed_forces = findMember(*loads, "distributed_forces")) {
            options.cfg.distributed_forces.clear();
            for (const JsonValue& item : requireArray(*distributed_forces, "loads.distributed_forces").array_items) {
                options.cfg.distributed_forces.push_back(parseDistributedForceJson(item));
            }
        }
        if (const JsonValue* spring_dampers = findMember(*loads, "spring_dampers")) {
            options.cfg.spring_dampers.clear();
            for (const JsonValue& item : requireArray(*spring_dampers, "loads.spring_dampers").array_items) {
                options.cfg.spring_dampers.push_back(parseSpringDamperJson(item));
            }
        }
    }

    if (const JsonValue* output = findMember(root, "output")) {
        requireObject(*output, "output");
        if (const JsonValue* directory = findMember(*output, "directory")) {
            options.output_dir = jsonString(*directory, "output.directory");
        }
        setIntIfPresent(*output, "history_interval", options.history_interval);
        setNumberIfPresent(*output, "release_history_window_s", options.release_history_window_s);
        setNumberIfPresent(*output, "retrieval_history_window_s", options.retrieval_history_window_s);
    }
}

void loadCaseConfig(const std::filesystem::path& path, RunOptions& options, JsonValue& profileInput) {
    const auto doc=parseJsonFile(path);
    const auto* model=findMember(doc,"model");
    const auto* element=model?findMember(*model,"element"):nullptr;
    const auto* line = findMember(doc,"line");
    const auto* ea = line ? findMember(*line,"EA") : nullptr;
    if(element && element->type==JsonValue::Type::String &&
       (element->string_value=="quadratic-rod" || element->string_value=="quadratic-rod-bilinear")){
        if (ea && ea->type == JsonValue::Type::Object) {
            const auto* topology=findMember(doc,"topology");
            const auto* kind=topology?findMember(*topology,"kind"):nullptr;
            const auto* strain=findMember(*model,"axial_strain");
            if(element->string_value!="quadratic-rod" || !kind || kind->type!=JsonValue::Type::String ||
               kind->string_value!="fixed-length" || !strain || strain->type!=JsonValue::Type::String ||
               strain->string_value!="pointwise")
                throw std::runtime_error("line.EA curve requires tension-only quadratic-rod, fixed-length and model.axial_strain=pointwise");
        }
        options.quadratic_case=path;return;
    }
    applyCaseConfig(path, doc, options);
    if (line) {
        if (findMember(*line, "materials") || findMember(*line, "sections")) {
            if (profileInput.type != JsonValue::Type::Null)
                throw std::runtime_error("material sections may only be defined once");
            profileInput = *line;
        }
    }
}

RunOptions parseArgs(int argc, char** argv) {
    RunOptions options;
    JsonValue profileInput;
    options.cfg = defaultCase();
    bool cli_enable_friction = false, cli_friction_coefficient = false;
    int config_count = 0;
    bool ea_override = false;

    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--case-config") {
            const bool had_curve = options.cfg.line.axial_curve != nullptr;
            loadCaseConfig(requireValue(i, argc, argv), options, profileInput);
            ++config_count;
            if (had_curve)
                throw std::runtime_error("line.EA curve requires a single --case-config");
        }
    }

    auto staticFlag = [&](const std::string& arg) {
        if (arg != "--static-preview" && arg != "--require-static") return false;
        if (options.require_static) throw std::invalid_argument("duplicate static startup option");
        options.require_static = true;
        options.static_preview = arg == "--static-preview";
        return true;
    };
    if(!options.quadratic_case.empty()){
        int inputs=0;
        for(int i=1;i<argc;++i){
            const std::string arg=argv[i];
            if(arg=="--case-config"){++inputs;(void)requireValue(i,argc,argv);}
            else if(arg=="--output") options.output_dir=requireValue(i,argc,argv);
            else if (!staticFlag(arg)) throw std::invalid_argument("quadratic-rod only accepts --case-config and --output; configure physics in JSON");
        }
        if(inputs!=1)throw std::invalid_argument("quadratic-rod requires exactly one input");
        return options;
    }
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--help") {
            printUsage(argv[0]);
            std::exit(0);
        } else if (staticFlag(arg)) {
            continue;
        } else if (arg == "--case-config") {
            (void)requireValue(i, argc, argv);
        } else if (arg == "--output") {
            options.output_dir = requireValue(i, argc, argv);
        } else if (arg == "--line-length") {
            options.cfg.line_length = parseDouble(i, argc, argv);
        } else if (arg == "--ds") {
            options.cfg.ds = parseDouble(i, argc, argv);
        } else if (arg == "--dt") {
            options.cfg.dt = parseDouble(i, argc, argv);
        } else if (arg == "--t-end") {
            options.cfg.t_end = parseDouble(i, argc, argv);
        } else if (arg == "--max-steps") {
            options.cfg.max_steps = parseInt(i, argc, argv);
            options.max_steps_provided = true;
        } else if (arg == "--history-interval") {
            options.history_interval = parseInt(i, argc, argv);
        } else if (arg == "--axial-diagnostics") {
            options.cfg.axial_diagnostics_enabled = true;
        } else if (arg == "--initial-geometry") {
            options.cfg.initial_geometry = parseInitialGeometry(requireValue(i, argc, argv));
        } else if (arg == "--initial-tip-offset-x") {
            options.cfg.initial_tip_offset.x = parseDouble(i, argc, argv);
        } else if (arg == "--initial-tip-offset-y") {
            options.cfg.initial_tip_offset.y = parseDouble(i, argc, argv);
        } else if (arg == "--initial-tip-offset-z") {
            options.cfg.initial_tip_offset.z = parseDouble(i, argc, argv);
        } else if (arg == "--element-model") {
            options.cfg.element_model = parseElementModel(requireValue(i, argc, argv),options);
        } else if (arg == "--integrator") {
            options.cfg.integrator = parseIntegrator(requireValue(i, argc, argv));
        } else if (arg == "--compression") {
            options.legacy_compression_set=true;
            options.cfg.compression = parseCompression(requireValue(i, argc, argv));
        } else if (arg == "--compression-ratio") {
            options.cfg.compression_ratio=parseDouble(i,argc,argv);
            if(!std::isfinite(options.cfg.compression_ratio))throw std::invalid_argument("compression_ratio must be finite");
        } else if (arg == "--current-x") {
            options.cfg.current_velocity.x = parseDouble(i, argc, argv);
        } else if (arg == "--current-y") {
            options.cfg.current_velocity.y = parseDouble(i, argc, argv);
        } else if (arg == "--current-z") {
            options.cfg.current_velocity.z = parseDouble(i, argc, argv);
        } else if (arg == "--tow-x") {
            options.cfg.tow_point_position.x = parseDouble(i, argc, argv);
        } else if (arg == "--tow-y") {
            options.cfg.tow_point_position.y = parseDouble(i, argc, argv);
        } else if (arg == "--tow-z") {
            options.cfg.tow_point_position.z = parseDouble(i, argc, argv);
        } else if (arg == "--boundary") {
            options.cfg.boundary = parseBoundary(requireValue(i, argc, argv));
        } else if (arg == "--tow-motion") {
            options.cfg.tow_point_motion = parseTowPointMotion(requireValue(i, argc, argv));
            if (options.cfg.tow_point_motion != TowPointMotionKind::Fixed) {
                options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            }
        } else if (arg == "--tow-csv") {
            options.cfg.tow_point_motion_csv = requireValue(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Table;
        } else if (arg == "--topology") {
            options.cfg.topology = parseTopology(requireValue(i, argc, argv));
        } else if (arg == "--payout-speed") {
            options.cfg.payout_speed = parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-speed-ramp") {
            options.cfg.payout_speed_time_function = parseRampTimeFunction(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-initial-first-edge-length") {
            options.cfg.payout_initial_first_edge_length = parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-min-first-edge-length") {
            options.cfg.payout_min_first_edge_length = parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--consistent-mass") {
            options.cfg.consistent_mass_enabled = true;
        } else if (arg == "--imex-axial-nonlinear") {
            options.cfg.imex_axial_nonlinear_enabled = true;
        } else if (arg == "--payout-material-transport") {
            options.cfg.payout_material_transport_enabled = true;
            options.cfg.payout_event_substepping_enabled = true;
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-event-substepping") {
            options.cfg.payout_event_substepping_enabled = true;
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-event-step-safety") {
            options.cfg.payout_event_step_safety_factor =
                parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-event-wave-periods") {
            options.cfg.payout_event_refinement_wave_periods =
                parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-release-strain-rate-mapping") {
            options.cfg.payout_release_strain_rate_mapping_enabled = true;
            options.cfg.payout_event_substepping_enabled = true;
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-event-residual-smoothing") {
            options.cfg.payout_event_residual_smoothing_enabled = true;
            options.cfg.payout_event_substepping_enabled = true;
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--payout-event-correction-periods") {
            options.cfg.payout_event_residual_smoothing_periods =
                parseDouble(i, argc, argv);
            options.cfg.topology = TopologyMode::PayoutRetrieval;
        } else if (arg == "--tow-vx") {
            options.cfg.tow_point_velocity.x = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
        } else if (arg == "--tow-vy") {
            options.cfg.tow_point_velocity.y = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
        } else if (arg == "--tow-vz") {
            options.cfg.tow_point_velocity.z = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
        } else if (arg == "--tow-amp-x") {
            options.cfg.tow_point_motion_amplitude.x = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
        } else if (arg == "--tow-amp-y") {
            options.cfg.tow_point_motion_amplitude.y = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
        } else if (arg == "--tow-amp-z") {
            options.cfg.tow_point_motion_amplitude.z = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
        } else if (arg == "--tow-frequency-hz") {
            options.cfg.tow_point_motion_frequency_hz = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
        } else if (arg == "--tow-phase") {
            options.cfg.tow_point_motion_phase = parseDouble(i, argc, argv);
            options.cfg.boundary = BoundaryConditionKind::PrescribedMotion;
            options.cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
        } else if (arg == "--tow-connection") {
            options.cfg.tow_connection = parseTowConnection(requireValue(i, argc, argv));
        } else if (arg == "--tow-moment-x") {
            options.cfg.tow_applied_moment.x = parseDouble(i, argc, argv);
            options.cfg.tow_connection = TowConnectionKind::AppliedBendingMoment;
        } else if (arg == "--tow-moment-y") {
            options.cfg.tow_applied_moment.y = parseDouble(i, argc, argv);
            options.cfg.tow_connection = TowConnectionKind::AppliedBendingMoment;
        } else if (arg == "--tow-moment-z") {
            options.cfg.tow_applied_moment.z = parseDouble(i, argc, argv);
            options.cfg.tow_connection = TowConnectionKind::AppliedBendingMoment;
        } else if (arg == "--seabed-z") {
            options.cfg.seabed_z = parseDouble(i, argc, argv);
            options.cfg.seabed_enabled = true;
        } else if (arg == "--seabed-grid") {
            options.cfg.seabed_grid_path = requireValue(i, argc, argv);
            options.cfg.seabed_enabled = true;
        } else if (arg == "--contact-geometry") {
            options.cfg.contact_geometry = parseContactGeometry(requireValue(i, argc, argv));
        } else if (arg == "--contact-basis") {
            options.cfg.contact_normal_basis = parseContactBasis(requireValue(i, argc, argv));
        } else if (arg == "--contact-stiffness-per-length") {
            options.per_length_contact_fields = true;
            options.cfg.contact_stiffness = parseDouble(i, argc, argv);
        } else if (arg == "--contact-damping-per-length") {
            options.per_length_contact_fields = true;
            options.cfg.contact_damping = parseDouble(i, argc, argv);
        } else if (arg == "--contact-stiffness") {
            options.per_node_contact_fields = true;
            options.cfg.contact_stiffness = parseDouble(i, argc, argv);
        } else if (arg == "--contact-damping") {
            options.per_node_contact_fields = true;
            options.cfg.contact_damping = parseDouble(i, argc, argv);
        } else if (arg == "--seabed-friction") {
            cli_enable_friction = true;
        } else if (arg == "--seabed-friction-coefficient") {
            options.cfg.seabed_friction_coefficient = parseDouble(i, argc, argv);
            cli_friction_coefficient = true;
        } else if (arg == "--seabed-static-friction-coefficient") {
            options.cfg.seabed_static_friction_coefficient = parseDouble(i, argc, argv);
            cli_friction_coefficient = true;
        } else if (arg == "--seabed-dynamic-friction-coefficient") {
            options.cfg.seabed_dynamic_friction_coefficient = parseDouble(i, argc, argv);
            cli_friction_coefficient = true;
        } else if (arg == "--seabed-tangential-damping") {
            options.cfg.seabed_tangential_damping = parseDouble(i, argc, argv);
        } else if (arg == "--seabed-friction-regularization-velocity") {
            options.cfg.seabed_friction_regularization_velocity = parseDouble(i, argc, argv);
        } else if (arg == "--nodal-force") {
            options.cfg.nodal_forces.push_back(parseNodalForce(i, argc, argv));
        } else if (arg == "--nodal-force-ramp") {
            options.cfg.nodal_forces.push_back(parseNodalForceRamp(i, argc, argv));
        } else if (arg == "--nodal-force-sine") {
            options.cfg.nodal_forces.push_back(parseNodalForceSinusoidal(i, argc, argv));
        } else if (arg == "--distributed-force") {
            options.cfg.distributed_forces.push_back(parseDistributedForce(i, argc, argv));
        } else if (arg == "--distributed-force-ramp") {
            options.cfg.distributed_forces.push_back(parseDistributedForceRamp(i, argc, argv));
        } else if (arg == "--distributed-force-sine") {
            options.cfg.distributed_forces.push_back(parseDistributedForceSinusoidal(i, argc, argv));
        } else if (arg == "--spring-damper") {
            options.cfg.spring_dampers.push_back(parseSpringDamper(i, argc, argv));
        } else if (arg == "--spring-damper-ramp") {
            options.cfg.spring_dampers.push_back(parseSpringDamperRamp(i, argc, argv));
        } else if (arg == "--spring-damper-sine") {
            options.cfg.spring_dampers.push_back(parseSpringDamperSinusoidal(i, argc, argv));
        } else if (arg == "--spring-rest-length") {
            if (options.cfg.spring_dampers.empty()) {
                throw std::runtime_error("--spring-rest-length requires a preceding spring-damper");
            }
            options.cfg.spring_dampers.back().rest_length = parseDouble(i, argc, argv);
        } else if (arg == "--mass-per-length") {
            options.cfg.line.mass_per_length = parseDouble(i, argc, argv);
        } else if (arg == "--wet-weight") {
            options.cfg.line.wet_weight_per_length = parseDouble(i, argc, argv);
        } else if (arg == "--diameter") {
            options.diameter_provided = true;
            options.cfg.line.diameter = parseDouble(i, argc, argv);
        } else if (arg == "--ea") {
            ea_override = true;
            options.cfg.line.EA = parseDouble(i, argc, argv);
        } else if (arg == "--ei") {
            options.cfg.line.EI = parseDouble(i, argc, argv);
        } else if (arg == "--cd-n") {
            options.cfg.line.Cd_n = parseDouble(i, argc, argv);
        } else if (arg == "--cd-t") {
            options.cfg.line.Cd_t = parseDouble(i, argc, argv);
        } else if (arg == "--added-mass") {
            options.cfg.line.added_mass_enabled = true;
        } else if (arg == "--ca-n") {
            options.cfg.line.Ca_n = parseDouble(i, argc, argv);
        } else if (arg == "--ca-t") {
            options.cfg.line.Ca_t = parseDouble(i, argc, argv);
        } else if (arg == "--damping") {
            options.cfg.line.damping_per_length = parseDouble(i, argc, argv);
        } else {
            throw std::runtime_error("unknown option: " + arg);
        }
    }

    if(options.bilinear_element){
        if(options.legacy_compression_set)throw std::invalid_argument("bilinear element conflicts with model.compression/--compression");
        options.cfg.compression=CompressionMode::Bilinear;
    }
    // Missing profile fields inherit the final line defaults, including CLI overrides.
    if (profileInput.type != JsonValue::Type::Null) readLineSections(profileInput, options.cfg);
    if (hasAxialCurve(options.cfg)) {
        if (config_count > 1) throw std::runtime_error("line.EA curve requires a single --case-config");
        if (ea_override) throw std::runtime_error("line.EA curve conflicts with --ea");
    }
    validateAxialMaterial(options.cfg);
    if (options.cfg.axial_diagnostics_enabled && (!options.cfg.imex_axial_nonlinear_enabled ||
        options.cfg.integrator != IntegratorKind::ImexAxial || options.history_interval <= 0))
        throw std::runtime_error("--axial-diagnostics requires nonlinear axial IMEX and a positive history interval");
    if (!options.cfg.sections.empty() && options.cfg.topology != TopologyMode::FixedLength)
        throw std::runtime_error("material sections require fixed length");
    if (options.cfg.dt <= 0.0) {
        throw std::runtime_error("dt must be positive");
    }
    if (options.cfg.t_end < 0.0) {
        throw std::runtime_error("t_end must be non-negative");
    }
    if (options.history_interval < 0) {
        throw std::runtime_error("history_interval must be non-negative");
    }
    if (!std::isfinite(options.release_history_window_s) || options.release_history_window_s < 0)
        throw std::runtime_error("release_history_window_s must be finite and non-negative");
    if (!std::isfinite(options.retrieval_history_window_s) || options.retrieval_history_window_s < 0)
        throw std::runtime_error("retrieval_history_window_s must be finite and non-negative");
    if (options.cfg.tow_point_motion_frequency_hz < 0.0) {
        throw std::runtime_error("tow_point_motion_frequency_hz must be non-negative");
    }
    if (options.cfg.payout_initial_first_edge_length < 0.0) {
        throw std::runtime_error("payout_initial_first_edge_length must be non-negative");
    }
    if (options.cfg.payout_min_first_edge_length < 0.0) {
        throw std::runtime_error("payout_min_first_edge_length must be non-negative");
    }
    if (options.cfg.payout_event_step_safety_factor <= 0.0) {
        throw std::runtime_error(
            "payout_event_step_safety_factor must be positive");
    }
    if (options.cfg.payout_event_refinement_wave_periods < 0.0) {
        throw std::runtime_error(
            "payout_event_refinement_wave_periods must be non-negative");
    }
    if (options.cfg.payout_event_residual_smoothing_periods < 0.0) {
        throw std::runtime_error(
            "payout_event_residual_smoothing_periods must be non-negative");
    }
    validateLoadTimeFunction(options.cfg.payout_speed_time_function, "payout speed");
    validateContactBasis(options);
    if (options.cfg.contact_geometry == ContactGeometry::Surface) {
        if (!options.diameter_provided) {
            const auto* materials = options.cfg.sections.empty() ? nullptr : findMember(profileInput, "materials");
            if (!materials || std::any_of(materials->array_items.begin(), materials->array_items.end(),
                    [](const JsonValue& row) { return !findMember(row, "diameter"); }))
                throw std::invalid_argument("surface contact requires explicit line.diameter or diameter on every material");
        } else if (!(options.cfg.line.diameter > 0.) || !std::isfinite(options.cfg.line.diameter)) {
            throw std::invalid_argument("surface contact requires a finite positive line.diameter");
        }
        if (options.cfg.seabed_enabled && (!(options.cfg.contact_stiffness > 0.) ||
            !std::isfinite(options.cfg.contact_stiffness) || !std::isfinite(options.cfg.contact_damping)))
            throw std::invalid_argument("surface contact requires finite coefficients and positive normal stiffness");
    }
    if (options.cfg.contact_stiffness < 0.0) {
        throw std::runtime_error("contact_stiffness must be non-negative");
    }
    // Resolve once after JSON and CLI overrides; an explicitly supplied zero is not a missing field.
    if (cli_enable_friction || cli_friction_coefficient) {
        options.cfg.seabed_friction_enabled = cli_enable_friction || options.cfg.seabed_friction_coefficient > 0.0
            || options.cfg.seabed_static_friction_coefficient > 0.0 || options.cfg.seabed_dynamic_friction_coefficient > 0.0;
    }
    if (options.cfg.seabed_friction_enabled && !options.friction_coefficient_provided && !cli_friction_coefficient) {
        options.cfg.seabed_friction_coefficient = 0.3;
    }
    if (options.cfg.contact_damping < 0.0) {
        throw std::runtime_error("contact_damping must be non-negative");
    }
    if (options.cfg.seabed_friction_coefficient < 0.0) {
        throw std::runtime_error("seabed_friction_coefficient must be non-negative");
    }
    if (options.cfg.seabed_static_friction_coefficient < 0.0) {
        throw std::runtime_error("seabed_static_friction_coefficient must be non-negative");
    }
    if (options.cfg.seabed_dynamic_friction_coefficient < 0.0) {
        throw std::runtime_error("seabed_dynamic_friction_coefficient must be non-negative");
    }
    if (options.cfg.seabed_tangential_damping < 0.0) {
        throw std::runtime_error("seabed_tangential_damping must be non-negative");
    }
    if (options.cfg.seabed_friction_regularization_velocity <= 0.0) {
        throw std::runtime_error("seabed_friction_regularization_velocity must be positive");
    }
    if (options.cfg.seabed_enabled && !options.cfg.seabed_grid_path.empty() &&
        !std::filesystem::exists(options.cfg.seabed_grid_path)) {
        throw std::runtime_error("seabed grid file does not exist: " + options.cfg.seabed_grid_path);
    }
    if (options.cfg.tow_point_motion == TowPointMotionKind::Table &&
        options.cfg.tow_point_motion_csv.empty()) {
        throw std::runtime_error("csv tow motion requires --tow-csv");
    }
    for (const NodalForceSpec& spec : options.cfg.nodal_forces) {
        if (spec.node < 0) {
            throw std::runtime_error("nodal force node index must be non-negative");
        }
        validateLoadTimeFunction(spec.time_function, "nodal force");
    }
    for (const DistributedForceSpec& spec : options.cfg.distributed_forces) {
        if (spec.reference == DistributedForceReference::Fairlead && (spec.s0 < 0.0 || spec.s1 < 0.0)) {
            throw std::runtime_error("distributed force arc-length interval must be non-negative");
        }
        if (spec.s1 <= spec.s0) {
            throw std::runtime_error("distributed force requires s1 > s0");
        }
        validateLoadTimeFunction(spec.time_function, "distributed force");
    }
    for (const SpringDamperSpec& spec : options.cfg.spring_dampers) {
        if (spec.node < 0) {
            throw std::runtime_error("spring-damper node index must be non-negative");
        }
        if (!std::isfinite(spec.rest_length) || spec.rest_length < 0.0) {
            throw std::runtime_error("spring-damper rest_length must be finite and non-negative");
        }
        if (spec.stiffness < 0.0) {
            throw std::runtime_error("spring-damper stiffness must be non-negative");
        }
        if (spec.damping < 0.0) {
            throw std::runtime_error("spring-damper damping must be non-negative");
        }
        validateLoadTimeFunction(spec.time_function, "spring-damper");
    }
    if (options.cfg.fairlead_mesh.enabled) validateLineInertia(options.cfg);
    if (!options.max_steps_provided) {
        double budget = std::ceil(options.cfg.t_end / options.cfg.dt);
        if (options.cfg.payout_event_substepping_enabled &&
            options.cfg.topology == TopologyMode::PayoutRetrieval) {
            const double minimum_step =
                std::min(
                    options.cfg.dt,
                    payoutEventStepSize(options.cfg));
            const auto& speed = options.cfg.payout_speed_time_function;
            double scale_bound = std::abs(speed.constant_scale);
            double reversals = 0.0;
            if (speed.kind == LoadTimeFunctionKind::PiecewiseLinear) {
                for (const auto& p:speed.points) scale_bound=std::max(scale_bound,std::abs(p.scale));
                reversals=2.*speed.points.size();
            } else if (speed.kind == LoadTimeFunctionKind::Ramp) {
                scale_bound = std::max(std::abs(speed.ramp_start_scale), std::abs(speed.ramp_end_scale));
                reversals = 1.0;
            } else if (speed.kind == LoadTimeFunctionKind::Sinusoidal) {
                scale_bound = std::abs(speed.sinusoidal_offset) + std::abs(speed.sinusoidal_amplitude);
                reversals = 2.0 * std::ceil(speed.sinusoidal_frequency_hz * options.cfg.t_end) + 1.0;
            }
            const double crossings = std::ceil(std::abs(options.cfg.payout_speed) * scale_bound *
                options.cfg.t_end / payoutNominalFirstEdgeLength(options.cfg)) + reversals + 2.0;
            // Event alignment and entering a refinement window each can split
            // a nominal substep; ceil(t_end/event_dt) alone is not a budget.
            budget = std::ceil(options.cfg.t_end / minimum_step) + 2.0 * crossings + 2.0;
        }
        const auto& c = options.cfg.tension_control;
        if (c.enabled && c.period > 0)
            budget += 4 * std::ceil(options.cfg.t_end / c.period) +
                      2 * std::ceil(c.max_speed * options.cfg.t_end / payoutNominalFirstEdgeLength(options.cfg));
        if (!std::isfinite(budget) || budget > std::numeric_limits<int>::max()) {
            throw std::runtime_error("automatic max_steps exceeds supported range");
        }
        options.cfg.max_steps = static_cast<int>(budget);
    }
    return options;
}

std::unique_ptr<EnvironmentField> makeEnvironment(const SolverCase& cfg) {
    if (!cfg.seabed_grid_path.empty()) {
        return std::make_unique<ConstantEnvironmentField>(
            cfg.current_velocity,
            loadRegularGridSeabedField(cfg.seabed_grid_path));
    }
    return std::make_unique<ConstantEnvironmentField>(
        cfg.current_velocity,
        cfg.seabed_enabled,
        cfg.seabed_z);
}

DynamicsSolver makeSolver(const SolverCase& cfg) {
    SimulationState state = cfg.topology == TopologyMode::PayoutRetrieval
                                ? makePayoutRetrievalInitialState(cfg)
                                : makeFixedLengthInitialState(cfg);

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());
    assembler.addModel(std::make_unique<NodalExternalForce>());
    assembler.addModel(std::make_unique<ArcLengthDistributedForce>());
    assembler.addModel(std::make_unique<SpringDamperForce>());
    assembler.addModel(std::make_unique<SeabedContactForce>());

    std::unique_ptr<InternalModel> internal_model;
    switch (cfg.element_model) {
    case ElementModelKind::CenterlineLumped:
        internal_model = std::make_unique<CenterlineLumpedModel>();
        break;
    case ElementModelKind::DerAxial:
        internal_model = std::make_unique<DerAxialModel>();
        break;
    case ElementModelKind::DerAxialBending:
        internal_model = std::make_unique<DerAxialBendingModel>();
        break;
    default:
        throw std::runtime_error("selected element model is not implemented by run_case");
    }

    std::unique_ptr<TimeIntegrator> integrator;
    switch (cfg.integrator) {
    case IntegratorKind::SemiImplicitEuler:
        integrator = std::make_unique<SemiImplicitEulerIntegrator>();
        break;
    case IntegratorKind::ImexAxial:
        integrator = std::make_unique<ImexAxialIntegrator>();
        break;
    default:
        throw std::runtime_error("selected integrator is not implemented by run_case");
    }

    std::unique_ptr<BoundaryCondition> boundary;
    switch (cfg.boundary) {
    case BoundaryConditionKind::FixedPoint:
        boundary = std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position);
        break;
    case BoundaryConditionKind::PrescribedMotion:
        boundary = std::make_unique<PrescribedTowPointBoundary>(cfg);
        break;
    default:
        throw std::runtime_error("selected boundary is not implemented by run_case");
    }

    std::unique_ptr<LineTopology> topology;
    switch (cfg.topology) {
    case TopologyMode::FixedLength:
        topology = std::make_unique<FixedLengthTopology>();
        break;
    case TopologyMode::PayoutRetrieval:
        topology = std::make_unique<PayoutRetrievalTopology>();
        break;
    default:
        throw std::runtime_error("selected topology is not implemented by run_case");
    }

    return DynamicsSolver(
        cfg,
        state,
        std::move(topology),
        std::make_unique<LinePropertyField>(),
        makeEnvironment(cfg),
        std::move(boundary),
        std::move(internal_model),
        std::move(integrator),
        std::move(assembler));
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& v : state.velocity) {
        value = std::max(value, v.norm());
    }
    return value;
}

double maxValue(const std::vector<double>& values) {
    return values.empty() ? 0.0 : *std::max_element(values.begin(), values.end());
}

double minValue(const std::vector<double>& values) {
    return values.empty() ? 0.0 : *std::min_element(values.begin(), values.end());
}

double maxAbsValue(const std::vector<double>& values) {
    double value = 0.0;
    for (double item : values) {
        value = std::max(value, std::abs(item));
    }
    return value;
}

double maxVecNorm(const std::vector<Vec3>& values) {
    double value = 0.0;
    for (const Vec3& item : values) {
        value = std::max(value, item.norm());
    }
    return value;
}

Vec3 nodeBendingForce(const SimulationState& state, std::size_t index) {
    return index < state.bending_force.size() ? state.bending_force[index] : Vec3{};
}

Vec3 nodeContactForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_force.size() ? state.contact_force[index] : Vec3{};
}

Vec3 nodeContactNormalForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_normal_force.size() ? state.contact_normal_force[index] : Vec3{};
}

Vec3 nodeContactFrictionForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_friction_force.size() ? state.contact_friction_force[index] : Vec3{};
}

Vec3 nodeContactTangentDriveForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_tangent_drive_force.size() ? state.contact_tangent_drive_force[index] : Vec3{};
}

double nodeContactPenetration(const SimulationState& state, std::size_t index) {
    return index < state.contact_penetration.size() ? state.contact_penetration[index] : 0.0;
}

double nodeContactTangentSpeed(const SimulationState& state, std::size_t index) {
    return index < state.contact_tangent_speed.size() ? state.contact_tangent_speed[index] : 0.0;
}

double nodeContactFrictionUtilization(const SimulationState& state, std::size_t index) {
    return index < state.contact_friction_utilization.size() ? state.contact_friction_utilization[index] : 0.0;
}

int nodeContactSticking(const SimulationState& state, std::size_t index) {
    return index < state.contact_sticking.size() ? static_cast<int>(state.contact_sticking[index]) : 0;
}

int nodeContactSlipping(const SimulationState& state, std::size_t index) {
    return index < state.contact_slipping.size() ? static_cast<int>(state.contact_slipping[index]) : 0;
}

std::ofstream openCsv(const std::filesystem::path& path) {
    std::ofstream out(path);
    if (!out) {
        throw std::runtime_error("failed to open history file for writing: " + path.string());
    }
    return out;
}

class HistoryWriter {
public:
    HistoryWriter(const std::filesystem::path& out_dir, bool event_precision, const SolverCase& cfg)
        : summary_(openCsv(out_dir / "summary_history.csv")),
          nodes_(openCsv(out_dir / "nodes_history.csv")),
          edges_(openCsv(out_dir / "edges_history.csv")),
          bending_transport_(cfg.payout_material_transport_enabled &&
                             cfg.element_model == ElementModelKind::DerAxialBending && cfg.line.EI > 0.),
          axial_diagnostics_(cfg.axial_diagnostics_enabled || hasAxialCurve(cfg)),
          node_ids_(cfg.topology == TopologyMode::PayoutRetrieval) {
        const bool signed_output = cfg.compression == CompressionMode::Bilinear;
        const bool material_transport = cfg.payout_material_transport_enabled;
        if (axial_diagnostics_) {
            constexpr auto digits = std::numeric_limits<double>::max_digits10;
            summary_.precision(digits); nodes_.precision(digits); edges_.precision(digits);
        } else if (event_precision) {
            summary_.precision(15); nodes_.precision(15); edges_.precision(15);
        }
        summary_ << "step,time,max_tension,min_tension,max_bending_force,max_node_added_mass,contact_node_count,"
                    "max_contact_penetration,max_contact_force,max_contact_normal_force,"
                    "max_contact_friction_force,max_contact_tangent_speed,"
                    "max_contact_tangent_drive_force,max_contact_friction_utilization,"
                    "contact_stick_node_count,contact_slip_node_count,"
                    "tow_applied_moment_x,tow_applied_moment_y,tow_applied_moment_z,"
                    "tow_recovered_moment_x,tow_recovered_moment_y,tow_recovered_moment_z,"
                    "tow_moment_error,tow_equivalent_force_norm,"
                    "external_nodal_force_total_x,external_nodal_force_total_y,external_nodal_force_total_z,"
                    "external_distributed_force_total_x,external_distributed_force_total_y,"
                    "external_distributed_force_total_z,"
                    "external_spring_force_total_x,external_spring_force_total_y,external_spring_force_total_z,"
                    "external_user_force_total_x,external_user_force_total_y,external_user_force_total_z,"
                    "max_external_nodal_force,max_external_distributed_force,max_external_spring_force,"
                    "payout_deployed_length,payout_speed,payout_first_edge_rest_length,"
                    "payout_min_first_edge_length,payout_first_edge_at_min,payout_first_edge_at_max,"
                    "actual_dt,topology_refined_step_count,topology_event_refinement_active,"
                    "payout_node_release_count,payout_node_retrieval_count,payout_last_topology_event_time,"
                    "topology_event_count,last_topology_event_kind,topology_event_time,"
                    "topology_event_inertial_mass_jump,topology_event_momentum_jump,"
                    "topology_event_kinetic_energy_jump,topology_event_elastic_energy_jump,"
                    "topology_event_wet_weight_potential_jump,topology_event_tracked_energy_jump,"
                    "topology_event_residual_before_max,topology_event_mapped_residual_after_max,"
                    "topology_event_local_mapped_residual_after_max,"
                    "topology_event_force_acceleration_jump_max,"
                    "topology_event_correction_active,topology_event_correction_duration,"
                    "topology_event_correction_remaining_time,"
                    "topology_event_correction_initial_max_force,"
                    "topology_event_correction_current_max_force,"
                    "topology_event_correction_net_force,topology_event_correction_impulse,"
                    "topology_event_correction_work,"
                    "topology_event_first_strain_rate_before,"
                    "topology_event_first_strain_rate_after,"
                    "topology_event_second_strain_rate_after,"
                    "topology_event_material_momentum_jump,topology_event_material_kinetic_energy_jump,"
                    "material_momentum_balance_error,material_energy_balance_error,"
                    "material_balance_available,"
                    "max_speed,max_strain,"
                    "max_abs_strain,steady_like,release_split_result,release_split_shift,"
                    "release_parent_tension,release_near_tension,release_far_tension,"
                    "fairlead_tension,tension_control_updates,control_sample_time,control_sample_tension,"
                    "control_filtered_tension,control_speed_command,control_integral,control_limited,"
                    "retrieval_near_tension,retrieval_far_tension,retrieval_merged_tension,last_retrieval_merge,"
                    "last_retrieval_direct_extension,consistent_water_momentum_x,consistent_water_momentum_y,"
                    "consistent_water_momentum_z,consistent_water_kinetic_energy,"
                    "topology_event_material_mass_jump,topology_event_water_momentum_jump,"
                    "topology_event_water_kinetic_energy_jump";
        if (bending_transport_) summary_<<",event_bending_energy_before_J,event_bending_energy_after_J,event_bending_energy_jump_J";
        if (material_transport) writeMaterialHistoryHeader(summary_);
        if (axial_diagnostics_)
            summary_ << ",axial_energy_J,axial_residual_N,axial_tolerance_N,axial_corrections,axial_range_rejections";
        summary_<<'\n';
        nodes_ << "step,time,node,s,x,y,z,vx,vy,vz,curvature,bending_fx,bending_fy,bending_fz,"
                  "bending_force,contact_fx,contact_fy,contact_fz,contact_force,contact_penetration,"
                  "contact_normal_force,contact_friction_fx,contact_friction_fy,contact_friction_fz,"
                  "contact_friction_force,contact_tangent_speed,contact_tangent_drive_force,"
                  "contact_friction_utilization,contact_sticking,contact_slipping"
               << (node_ids_ ? ",node_id\n" : "\n");
        edges_ << "step,time,edge,s_mid,node_i,node_j,x_mid,y_mid,z_mid,length,rest_length,tension,strain"
               << (signed_output?",axial_force_N\n":"\n");
    }

    void writeFrame(const DynamicsSolver& solver) {
        const SimulationState& state = solver.state();
        const SolverDiagnostics& diagnostics = solver.diagnostics();
        const int step = diagnostics.step_count;
        const double time = state.time;
        const double speed = maxSpeed(state);
        const TowConnectionDiagnostics tow = computeTowConnectionDiagnostics(solver.config(), state);
        const SeabedContactSummary contact = computeSeabedContactSummary(state);
        const ExternalLoadSummary external = computeExternalLoadSummary(solver.config(), state);

        summary_ << step << ',' << time << ',' << maxValue(state.tension) << ',' << minValue(state.tension)
                  << ',' << maxVecNorm(state.bending_force)
                  << ',' << maxNodeAddedMass(state)
                  << ',' << contact.contact_node_count << ',' << contact.max_penetration
                 << ',' << contact.max_contact_force
                 << ',' << contact.max_contact_normal_force
                 << ',' << contact.max_contact_friction_force
                 << ',' << contact.max_contact_tangent_speed
                 << ',' << contact.max_contact_tangent_drive_force
                 << ',' << contact.max_contact_friction_utilization
                 << ',' << contact.contact_stick_node_count
                 << ',' << contact.contact_slip_node_count
                 << ',' << tow.applied_moment.x << ',' << tow.applied_moment.y << ',' << tow.applied_moment.z
                 << ',' << tow.recovered_moment.x << ',' << tow.recovered_moment.y << ',' << tow.recovered_moment.z
                 << ',' << tow.moment_error << ',' << tow.equivalent_force_norm
                 << ',' << external.nodal_total.x << ',' << external.nodal_total.y << ',' << external.nodal_total.z
                 << ',' << external.distributed_total.x << ',' << external.distributed_total.y
                 << ',' << external.distributed_total.z
                 << ',' << external.spring_total.x << ',' << external.spring_total.y << ',' << external.spring_total.z
                 << ',' << external.user_total.x << ',' << external.user_total.y << ',' << external.user_total.z
                 << ',' << external.max_nodal_force << ',' << external.max_distributed_force
                 << ',' << external.max_spring_force
                 << ',' << state.payout_deployed_length
                 << ',' << state.payout_speed
                 << ',' << state.payout_first_edge_rest_length
                 << ',' << state.payout_min_first_edge_length
                 << ',' << static_cast<int>(state.payout_first_edge_at_min)
                 << ',' << static_cast<int>(state.payout_first_edge_at_max)
                 << ',' << diagnostics.last_dt
                 << ',' << diagnostics.topology_refined_step_count
                 << ',' << (diagnostics.topology_event_refinement_active ? 1 : 0)
                  << ',' << state.payout_node_release_count
                  << ',' << state.payout_node_retrieval_count
                  << ',' << state.payout_last_topology_event_time
                  << ',' << diagnostics.topology_event_count
                  << ',' << static_cast<int>(diagnostics.last_topology_event_kind)
                  << ',' << diagnostics.topology_event_time
                  << ',' << diagnostics.topology_event_inertial_mass_jump
                  << ',' << diagnostics.topology_event_momentum_jump.norm()
                  << ',' << diagnostics.topology_event_kinetic_energy_jump
                  << ',' << diagnostics.topology_event_elastic_energy_jump
                  << ',' << diagnostics.topology_event_wet_weight_potential_jump
                  << ',' << diagnostics.topology_event_tracked_energy_jump
                  << ',' << diagnostics.topology_event_residual_before_max
                  << ',' << diagnostics.topology_event_mapped_residual_after_max
                  << ',' << diagnostics.topology_event_local_mapped_residual_after_max
                  << ',' << diagnostics.topology_event_force_acceleration_jump_max
                  << ',' << (diagnostics.topology_event_correction_active ? 1 : 0)
                  << ',' << diagnostics.topology_event_correction_duration
                  << ',' << diagnostics.topology_event_correction_remaining_time
                  << ',' << diagnostics.topology_event_correction_initial_max_force
                  << ',' << diagnostics.topology_event_correction_current_max_force
                  << ',' << diagnostics.topology_event_correction_net_force
                  << ',' << diagnostics.topology_event_correction_impulse
                  << ',' << diagnostics.topology_event_correction_work
                  << ',' << diagnostics.topology_event_first_strain_rate_before
                  << ',' << diagnostics.topology_event_first_strain_rate_after
                  << ',' << diagnostics.topology_event_second_strain_rate_after
                  << ',' << diagnostics.topology_event_material_momentum_jump.norm()
                  << ',' << diagnostics.topology_event_material_kinetic_energy_jump
                  << ',' << diagnostics.material_momentum_balance_error
                  << ',' << diagnostics.material_energy_balance_error
                  << ',' << (diagnostics.material_balance_initialized ? 1 : 0)
                  << ',' << speed << ',' << maxValue(state.strain)
                 << ',' << maxAbsValue(state.strain) << ',' << (speed < 1e-3 ? "true" : "false")
                 << ',' << diagnostics.release_split_result << ',' << diagnostics.release_split_shift
                 << ',' << diagnostics.release_parent_tension << ',' << diagnostics.release_near_tension
                 << ',' << diagnostics.release_far_tension << ',' << (state.tension.empty() ? 0.0 : state.tension.front())
                 << ',' << diagnostics.tension_control_updates << ',' << diagnostics.control_sample_time
                 << ',' << diagnostics.control_sample_tension << ',' << diagnostics.control_filtered_tension
                 << ',' << diagnostics.control_speed_command << ',' << diagnostics.control_integral
                 << ',' << diagnostics.control_limited << ',' << diagnostics.retrieval_near_tension
                 << ',' << diagnostics.retrieval_far_tension << ',' << diagnostics.retrieval_merged_tension
                 << ',' << state.last_retrieval_merge << ',' << state.last_retrieval_direct_extension
                 << ',' << diagnostics.consistent_water_momentum.x << ',' << diagnostics.consistent_water_momentum.y
                 << ',' << diagnostics.consistent_water_momentum.z << ',' << diagnostics.consistent_water_kinetic_energy
                 << ',' << diagnostics.topology_event_material_mass_jump << ',' << diagnostics.topology_event_water_momentum_jump.norm()
                 << ',' << diagnostics.topology_event_water_kinetic_energy_jump;
        if (bending_transport_) summary_<<','<<diagnostics.event_bending_energy_before<<','<<diagnostics.event_bending_energy_after
            <<','<<(diagnostics.event_bending_energy_after-diagnostics.event_bending_energy_before);
        if (solver.config().payout_material_transport_enabled) writeMaterialHistoryValues(summary_, diagnostics);
        if (axial_diagnostics_) {
            const auto& a = diagnostics.axial;
            summary_ << ',' << straightAxialEnergy(solver.config(),state) << ',' << a.residual_N
                     << ',' << a.tolerance_N << ',' << a.corrections << ',' << a.range_rejections;
        }
        summary_<<'\n';

        for (std::size_t i = 0; i < state.nodeCount(); ++i) {
            const Vec3 bending = nodeBendingForce(state, i);
            const Vec3 contact_force = nodeContactForce(state, i);
            const Vec3 contact_normal = nodeContactNormalForce(state, i);
            const Vec3 contact_friction = nodeContactFrictionForce(state, i);
            const Vec3 contact_drive = nodeContactTangentDriveForce(state, i);
            nodes_ << step << ',' << time << ',' << i << ',' << state.s[i] << ',' << state.position[i].x
                   << ',' << state.position[i].y << ',' << state.position[i].z << ',' << state.velocity[i].x
                   << ',' << state.velocity[i].y << ',' << state.velocity[i].z << ','
                   << (i < state.curvature.size() ? state.curvature[i] : 0.0) << ','
                   << bending.x << ',' << bending.y << ',' << bending.z << ',' << bending.norm() << ','
                   << contact_force.x << ',' << contact_force.y << ',' << contact_force.z << ','
                   << contact_force.norm() << ',' << nodeContactPenetration(state, i) << ','
                   << contact_normal.norm() << ',' << contact_friction.x << ',' << contact_friction.y
                   << ',' << contact_friction.z << ',' << contact_friction.norm() << ','
                   << nodeContactTangentSpeed(state, i) << ',' << contact_drive.norm() << ','
                   << nodeContactFrictionUtilization(state, i) << ',' << nodeContactSticking(state, i)
                   << ',' << nodeContactSlipping(state, i);
            if (node_ids_) nodes_ << ',' << state.node_id.at(i);
            nodes_ << '\n';
        }

        for (std::size_t e = 0; e < state.edgeCount(); ++e) {
            const std::size_t i = state.edge_i[e];
            const std::size_t j = state.edge_j[e];
            const Vec3 mid = (state.position[i] + state.position[j]) * 0.5;
            const double s_mid = 0.5 * (state.s[i] + state.s[j]);
            edges_ << step << ',' << time << ',' << e << ',' << s_mid << ',' << i << ',' << j << ','
                   << mid.x << ',' << mid.y << ',' << mid.z << ',' << state.edge_length[e] << ','
                   << state.rest_length[e] << ',' << state.tension[e] << ',' << state.strain[e];
            if(solver.config().compression==CompressionMode::Bilinear)
                edges_ << ',' << edgeAxialResponse(solver.config(), state, e).force;
            edges_ << '\n';
        }
    }

private:
    std::ofstream summary_;
    std::ofstream nodes_;
    std::ofstream edges_;
    bool bending_transport_;
    bool axial_diagnostics_;
    bool node_ids_;
};

// This is a lower bound. Events may shorten steps, so the runtime cap still applies.
std::string stepBudgetError(const SolverCase& cfg) {
    if (!(cfg.dt > 0.) || cfg.t_end < 0. || cfg.max_steps <= 0)
        return "dt and max_steps must be positive and t_end non-negative";
    const double steps = cfg.t_end / cfg.dt;
    const double minimum = cfg.t_end == 0. ? 0. : std::max(1., std::ceil(
        steps - 8 * std::numeric_limits<double>::epsilon() * steps));
    if (!std::isfinite(steps) || minimum > std::numeric_limits<int>::max())
        return "required max_steps exceeds supported range";
    if (cfg.max_steps >= minimum) return {};
    std::ostringstream msg;
    msg << "insufficient max_steps=" << cfg.max_steps << "; need at least " << static_cast<int>(minimum)
        << " for t_end=" << cfg.t_end << " s at dt=" << cfg.dt << " s";
    return msg.str();
}

bool shouldContinue(const SolverCase& cfg, const DynamicsSolver& solver) {
    return solver.diagnostics().step_count < cfg.max_steps && solver.state().time < cfg.t_end;
}

StepResult runSolver(const RunOptions& options, DynamicsSolver& solver) {
    RunProgress progress(options.cfg.t_end);
    std::unique_ptr<HistoryWriter> history;
    int last_written_step = 0;
    const bool event_history = options.release_history_window_s > 0 || options.retrieval_history_window_s > 0;
    if (options.history_interval > 0 || event_history || options.static_preview) {
        std::filesystem::create_directories(options.output_dir);
        const bool precise_history = event_history || options.cfg.initialization.enabled ||
                                     options.cfg.initial_geometry == InitialGeometryKind::Polyline;
        history = std::make_unique<HistoryWriter>(options.output_dir, precise_history, options.cfg);
        history->writeFrame(solver);
    }

    if (const auto error = stepBudgetError(options.cfg); !error.empty()) {
        StepResult failed;
        failed.status = SolverStatus::Failed;
        failed.message = error;
        return failed;
    }
    if (options.static_preview) return StepResult::accepted(0.);
    while (solver.state().time < options.cfg.t_end) {
        StepResult result = solver.step();
        if (result.status != SolverStatus::Ok) {
            if (history && last_written_step != solver.diagnostics().step_count) history->writeFrame(solver);
            return result;
        }
        const int step = solver.diagnostics().step_count;
        progress.accepted(step, solver.state().time);
        const bool final_step = !shouldContinue(options.cfg, solver);
        const auto& d = solver.diagnostics();
        const double window = d.last_topology_event_kind == TopologyEventKind::Retrieval ? options.retrieval_history_window_s :
            (d.last_topology_event_kind == TopologyEventKind::PayoutRelease ? options.release_history_window_s : 0.0);
        const bool in_window = window > 0 && solver.state().time - d.topology_event_time <= window;
        if (history && ((options.history_interval > 0 && step % options.history_interval == 0) || in_window || final_step)) {
            history->writeFrame(solver);
            last_written_step = step;
        }
    }
    return StepResult::accepted(solver.diagnostics().last_dt);
}

void writeOutputs(const std::filesystem::path& out_dir, const SolverCase& cfg,
                  const DynamicsSolver& solver, const StepResult& result, bool static_preview) {
    std::filesystem::create_directories(out_dir);
    writeCaseJson(out_dir / "case.json", cfg);
    writeLineCsv(out_dir / "line.csv", solver.state(), cfg.topology == TopologyMode::PayoutRetrieval);
    writeEdgeCsv(out_dir / "edges.csv", solver.state(), &cfg);
    writeSummaryJson(out_dir / "summary.json", cfg, solver.state(), solver.diagnostics(), result, static_preview);
}

}  // namespace

SolverCase readRunCaseConfig(int argc,char** argv) {
    auto opts=parseArgs(argc,argv);
    if(!opts.quadratic_case.empty())throw std::invalid_argument("quadratic-rod uses a spline control state, not a legacy SolverCase");
    return opts.cfg;
}

// A restricted numerical input for the C1 rod. Reject unrelated physics
// rather than accepting a standard wet-line case and silently ignoring it.
static void runQuadraticCase(const RunOptions& request) {
    const auto& file = request.quadratic_case;
    const auto& out = request.output_dir;
    const auto doc=parseJsonFile(file);
    const auto keys=[](const JsonValue& obj,const std::vector<std::string>& allowed){
        for(const auto& item:requireObject(obj,"quadratic case").object_items)
            if(std::find(allowed.begin(),allowed.end(),item.first)==allowed.end())
                throw std::invalid_argument("unsupported quadratic case field: "+item.first);
    };
    const auto member=[](const JsonValue& obj,const char* k)->const JsonValue&{return requireMember(obj,k,"quadratic case");};
    const auto num=[&](const JsonValue& obj,const char* k){return jsonNumber(member(obj,k),k);};
    const auto readStrain=[](const JsonValue& model){
        const auto* value=findMember(model,"axial_strain");
        if(!value)return RodAxialStrain::TwoPointLinear;
        const auto name=jsonString(*value,"model.axial_strain");
        if(name=="two-point-linear")return RodAxialStrain::TwoPointLinear;
        if(name=="pointwise")return RodAxialStrain::Pointwise;
        if(name=="linear-projection")return RodAxialStrain::LinearProjection;
        throw std::invalid_argument("model.axial_strain must be two-point-linear, pointwise or linear-projection");
    };
    if(jsonString(member(member(doc,"topology"),"kind"),"topology.kind")=="fixed-length"){
        keys(doc,{"model","line","time","topology","geometry","output","environment","loads","initialization"});
        keys(member(doc,"topology"),{"kind"});
        const auto& model=member(doc,"model");
        keys(model,{"element","compression_ratio","mass_discretization","axial_strain"});
        const bool bilinear=jsonString(member(model,"element"),"element")=="quadratic-rod-bilinear";
        if(!bilinear && findMember(model,"compression_ratio"))throw std::invalid_argument("compression ratio requires bilinear rod");
        if(const auto* m=findMember(model,"mass_discretization"))
            if(jsonString(*m,"mass_discretization")!="consistent")throw std::invalid_argument("fixed wet rod requires consistent mass");
        const auto& geometry=member(doc,"geometry");keys(geometry,{"line_length","ds","initial"});
        keys(member(geometry,"initial"),{"kind"});
        const auto& time=member(doc,"time");keys(time,{"dt","t_end","max_steps"});
        keys(member(doc,"line"),{"mass_per_length","wet_weight_per_length","diameter","EA","EI","Cd_n","Cd_t","added_mass_enabled","Ca_n","Ca_t","damping_per_length"});
        const auto& env=member(doc,"environment");keys(env,{"water"});
        const auto& water=member(env,"water");keys(water,{"rho","current"});
        if(const auto* cur=findMember(water,"current"))keys(*cur,{"kind","velocity"});
        if(const auto* loads=findMember(doc,"loads")){
            keys(*loads,{"nodal_forces"});
            if(const auto* items=findMember(*loads,"nodal_forces"))
                for(const auto& item:requireArray(*items,"nodal_forces").array_items)keys(item,{"node","force","time_function"});
        }
        keys(member(doc,"output"),{"history_interval"});
        RunOptions options;options.cfg=defaultCase();
        applyCaseConfig(file,doc,options,false);
        auto& c=options.cfg;
        c.compression_ratio=bilinear?num(model,"compression_ratio"):0.;
        if(!options.max_steps_provided)c.max_steps=std::numeric_limits<int>::max();
        if (const auto error = stepBudgetError(c); !error.empty()) throw std::invalid_argument(error);
        if (request.require_static && !c.initialization.enabled)
            throw std::invalid_argument("initialization.mode=static required");
        runFixedWetRod(c,bilinear,readStrain(model),options.history_interval,file,out,request.static_preview);
        return;
    }
    if (request.require_static) throw std::invalid_argument("static equilibrium requires fixed length");
    keys(doc,{"model","line","time","topology","geometry","output"});
    const auto& model=member(doc,"model");
    const bool bilinear=jsonString(member(model,"element"),"model.element")=="quadratic-rod-bilinear";
    if(bilinear)keys(model,{"element","bending_quadrature","bending_coordinates","compression_ratio","axial_strain"});
    else keys(model,{"element","bending_quadrature","bending_coordinates","axial_strain"});
    const double ratio=bilinear?num(model,"compression_ratio"):0.;
    auto coordinates=RodBendingCoordinates::Absolute;
    if(const auto* setting=findMember(model,"bending_coordinates")){
        const auto name=jsonString(*setting,"model.bending_coordinates");
        if(name=="neighbor-differences")coordinates=RodBendingCoordinates::NeighborDifferences;
        else if(name!="absolute")throw std::invalid_argument("unknown quadratic bending_coordinates: "+name);
    }
    auto bending_rule=RodBendingQuadrature::Gauss5;
    if(const auto* setting=findMember(model,"bending_quadrature")){
        const auto name=jsonString(*setting,"model.bending_quadrature");
        if(name=="local-gauss5")bending_rule=RodBendingQuadrature::LocalGauss5;
        else if(name!="gauss5")throw std::invalid_argument("unknown quadratic bending_quadrature: "+name);
    }
    const auto& line=member(doc,"line");keys(line,{"EA","EI","mass_per_length"});
    const auto& time=member(doc,"time");keys(time,{"dt","t_end","max_iterations","relax_reversals","reversal_weight","max_retry_halvings","raw_tolerance_ms2"});
    const auto* tol=findMember(time,"raw_tolerance_ms2");
    const double raw_tolerance=tol?jsonNumber(*tol,"time.raw_tolerance_ms2"):QuadraticRod::default_raw_tolerance;
    int max_halvings=0;
    if(const auto* setting=findMember(time,"max_retry_halvings")){
        const double n=jsonNumber(*setting,"time.max_retry_halvings");
        if(!(n>=0 && n<=8 && n==std::floor(n)))throw std::invalid_argument("time.max_retry_halvings must be an integer in [0,8]");
        max_halvings=static_cast<int>(n);
    }
    const auto* relaxation=findMember(time,"relax_reversals");
    const bool relax_reversals=relaxation && jsonBool(*relaxation,"time.relax_reversals");
    double reversal_weight=.5;
    if(const auto* val=findMember(time,"reversal_weight")){
        if(!relax_reversals)throw std::invalid_argument("time.reversal_weight requires relax_reversals");
        reversal_weight=jsonNumber(*val,"time.reversal_weight");
    }
    int max_iterations=QuadraticRod::default_max_iterations;
    if(const auto* value=findMember(time,"max_iterations")){
        const double limit=jsonNumber(*value,"time.max_iterations");
        if(!(limit>=1. && limit<=std::numeric_limits<int>::max() && limit==std::floor(limit)))
            throw std::invalid_argument("time.max_iterations must be a positive integer within int range");
        max_iterations=static_cast<int>(limit);
    }
    const auto& topo=member(doc,"topology");keys(topo,{"kind","payout_retrieval"});
    if(jsonString(member(topo,"kind"),"topology.kind")!="payout-retrieval")
        throw std::invalid_argument("quadratic-rod expects payout-retrieval; set speed=0 for fixed length");
    const auto& drive=member(topo,"payout_retrieval");keys(drive,{"speed","min_first_edge_length"});
    const auto& geometry=member(doc,"geometry");keys(geometry,{"material_knots","initial"});
    const auto& initial=member(geometry,"initial");keys(initial,{"kind","positions","material_velocities"});
    if(jsonString(member(initial,"kind"),"initial.kind")!="greville-samples")throw std::invalid_argument("expected greville-samples");
    const auto& output=member(doc,"output");keys(output,{"history_interval","material_bands","trace_nominal_step"});
    std::optional<int> trace_step;
    if(const auto* setting=findMember(output,"trace_nominal_step"))
        trace_step=jsonInt(*setting,"output.trace_nominal_step");
    const auto array=[&](const JsonValue& o,const char* k)->const std::vector<JsonValue>&{return requireArray(member(o,k),k).array_items;};
    std::vector<double> knots;
    for(const auto& x:array(geometry,"material_knots"))knots.push_back(jsonNumber(x,"material knot"));
    const auto vectors=[&](const char* k){std::vector<Vec3> v;for(const auto& x:array(initial,k))v.push_back(jsonVec3(x,k));return v;};
    const double u=num(drive,"speed"),dt=num(time,"dt"),end=num(time,"t_end"),
        outDt=dt*jsonInt(member(output,"history_interval"),"history_interval"),minimum=num(drive,"min_first_edge_length");
    const auto strain=readStrain(model);
    if(strain==RodAxialStrain::LinearProjection && u!=0.)
        throw std::invalid_argument("linear-projection requires fixed material length in the dry release driver");
    QuadraticRod rod(knots,num(line,"EA"),num(line,"EI"),num(line,"mass_per_length"),u,max_iterations,relax_reversals,bending_rule,reversal_weight,coordinates,raw_tolerance,
                     bilinear?RodAxialLaw::ElasticRod:RodAxialLaw::TensionOnly,ratio,strain);
    rod.initialize(vectors("positions"),vectors("material_velocities"));
    if(!(dt>0 && end>=dt && outDt>=dt && minimum>0 && std::isfinite(end+dt+outDt+minimum)) ||
       end/dt>1e8 || outDt/dt>1e8 || std::abs(end/dt-std::round(end/dt))>1e-7 ||
       std::abs(outDt/dt-std::round(outDt/dt))>1e-7 || (u>0 && knots.size()<3))
        throw std::invalid_argument("invalid quadratic time or release grid");
    std::vector<std::pair<double,double>> bands;
    for(const auto& row:array(output,"material_bands")){
        const auto& a=requireArray(row,"material band").array_items;
        if(a.size()!=2)throw std::invalid_argument("band expects two material bounds");
        const double lo=jsonNumber(a[0],"band start"),hi=jsonNumber(a[1],"band end");
        if(!(lo>=knots.front() && hi<=knots.back() && hi>lo))throw std::invalid_argument("invalid material band");
        bands.emplace_back(lo,hi);
    }
    std::filesystem::create_directories(out);
    if(trace_step && (*trace_step<1 || *trace_step>std::llround(end/dt)))
        throw std::invalid_argument("trace_nominal_step is outside the requested run");
    std::optional<QuadraticStepTrace> recorder;
    if(trace_step)recorder.emplace(out);
    const RodAttemptObserver trace=[&](const QuadraticRod& state,double t,double step,int depth){
        return recorder->begin(state,t,step,depth,u);
    };
    const RodAttemptObserver* active_trace=nullptr;
    if(!std::filesystem::exists(out/"case.json") || !std::filesystem::equivalent(file,out/"case.json"))
        std::filesystem::copy_file(file,out/"case.json",std::filesystem::copy_options::overwrite_existing);
    auto stream=[&](const char* name){
        std::ofstream f;f.exceptions(std::ios::failbit|std::ios::badbit);f.open(out/name);f<<std::setprecision(16);return f;
    };
    auto hist=stream("rod_history.csv"), bandsOut=stream("bands.csv"),shape=stream("shape.csv");
    hist<<"time_s,release_count,spans,geom_length_m,px,py,pz,kinetic_J,axial_J,bending_J\n";
    bandsOut<<"time_s,release_count,material_start,material_end,tension_N,moment_Nm"<<(bilinear?",axial_force_N\n":"\n");
    shape<<"time_s,release_count,material,x,y,z,vx,vy,vz,tension_N,moment_Nm"<<(bilinear?",axial_force_N\n":"\n");
    int count=0;
    std::ofstream iteration_log;
    if(relax_reversals || max_halvings){
        iteration_log=stream("iterations.csv");
        iteration_log<<"start_s,dt_s,release_count,accepted,iterations,half_updates,raw_error_ms2";
        if(max_halvings)iteration_log<<",nominal_step,retry_depth,nominal_committed";
        iteration_log<<'\n';
    }
    struct SegmentLog {int releases;std::vector<RodStepAttempt> attempts;};
    std::vector<SegmentLog> pending_log;
    auto writeAttempts=[&](int step,bool committed){
        for(const auto& seg:pending_log)for(const auto& a:seg.attempts)
            iteration_log<<a.start<<','<<a.dt<<','<<seg.releases<<','<<a.accepted<<','<<a.stats.iterations<<','
                <<a.stats.half_updates<<','<<a.stats.raw_error<<','<<step<<','<<a.depth<<','<<committed<<'\n';
        pending_log.clear();
    };
    auto advanceRod=[&](double start,double step){
        if(max_halvings){
            pending_log.push_back({count,{}});
            advanceQuadraticInterval(rod,start,step,max_halvings,pending_log.back().attempts,active_trace);
            return;
        }
        const auto observer=active_trace?(*active_trace)(rod,start,step,0):RodIterationObserver{};
        if(!relax_reversals){rod.step(step,{},nullptr,observer?&observer:nullptr);return;}
        RodIterationStats stats;
        auto record=[&](bool accepted){
            iteration_log<<start<<','<<step<<','<<count<<','<<accepted<<','<<stats.iterations<<','
                         <<stats.half_updates<<','<<stats.raw_error<<'\n';
        };
        try{rod.step(step,{},&stats,observer?&observer:nullptr);}catch(...){record(false);throw;}
        record(true);
    };
    auto writeFrame=[&](double t,const QuadraticRod& rod,int count){
        const auto& c=rod.cuts();const auto a=rod.integrate(c.front(),c.back());
        hist<<t<<','<<count<<','<<c.size()-1<<','<<a.length<<','<<a.momentum.x<<','<<a.momentum.y<<','<<a.momentum.z
            <<','<<a.kinetic<<','<<a.axial<<','<<a.bending<<'\n';
        for(auto [lo,hi]:bands){const auto v=rod.integrate(lo,hi);bandsOut<<t<<','<<count<<','<<lo<<','<<hi
            <<','<<v.tension/(hi-lo)<<','<<v.moment/(hi-lo);
            if(bilinear)bandsOut<<','<<v.axial_force/(hi-lo);
            bandsOut<<'\n';}
        auto sites=rod.sites();sites.insert(sites.end(),c.begin()+1,c.end()-1);std::sort(sites.begin(),sites.end());
        for(auto s:sites){const auto v=rod.sample(s);shape<<t<<','<<count<<','<<s<<','<<v.position.x<<','<<v.position.y<<','<<v.position.z
            <<','<<v.material_velocity.x<<','<<v.material_velocity.y<<','<<v.material_velocity.z<<','<<v.tension<<','<<v.moment;
            if(bilinear)shape<<','<<v.axial_force;
            shape<<'\n';}
    };
    struct EventFrame {double time;QuadraticRod state;int releases;};
    std::vector<EventFrame> staged;
    auto eventFrame=[&](double t){
        if(max_halvings)staged.push_back({t,rod,count});else writeFrame(t,rod,count);
    };
    writeFrame(0,rod,count);const int steps=int(std::llround(end/dt)), stride=int(std::llround(outDt/dt));
    RunProgress progress(end);
    for(int idx=1;idx<=steps;++idx){
        active_trace=trace_step && idx==*trace_step?&trace:nullptr;
        const double t=(idx-1)*dt;double used=0.;bool justReleased=false;
        std::optional<QuadraticRod> before_event;
        const int initial_count=count;
        try{
            while(used<dt){
                const auto& c=rod.cuts();
                const double wait=u>0?((c[2]-c[1])+minimum-(c[1]-c[0]))/u:std::numeric_limits<double>::infinity();
                if(wait < -1e-10)throw std::invalid_argument("initial or post-release first span exceeds release threshold");
                const double left=dt-used;
                if(wait>left+1e-10){advanceRod(t+used,left);break;}
                if(max_halvings && !before_event)before_event=rod;
                double advance=std::clamp(wait,0.,left);if(left-advance<1e-10)advance=left;
                if(advance>0.)advanceRod(t+used,advance);
                used+=advance;eventFrame(t+used);
                const double split=rod.cuts()[1]-(rod.cuts()[2]-rod.cuts()[1]);
                rod.split(split);++count;eventFrame(t+used);
                justReleased=used==dt;
            }
        }catch(...){
            if(max_halvings){
                if(before_event)rod=std::move(*before_event);
                count=initial_count;staged.clear();writeAttempts(idx,false);
            }
            throw;
        }
        if(max_halvings){
            writeAttempts(idx,true);
            for(const auto& f:staged)writeFrame(f.time,f.state,f.releases);
            staged.clear();
        }
        if(!justReleased && (idx%stride==0 || idx==steps))writeFrame(idx*dt,rod,count);
        progress.accepted(idx, idx*dt);
    }
    std::cout<<"quadratic-rod final_time="<<end<<" releases="<<count<<" output="<<out.string()<<"\n";
}

int runCaseMain(int argc, char** argv) {
    try {
        RunOptions options = parseArgs(argc, argv);
        if(!options.quadratic_case.empty()){runQuadraticCase(options);return 0;}
        if (options.require_static && !options.cfg.initialization.enabled)
            throw std::invalid_argument("initialization.mode=static required");
        DynamicsSolver solver = makeSolver(options.cfg);
        const StepResult result = runSolver(options, solver);
        writeOutputs(options.output_dir, options.cfg, solver, result, options.static_preview);

        std::cout << "steps=" << solver.diagnostics().step_count << "\n";
        std::cout << "final_time=" << solver.state().time << "\n";
        std::cout << "history_interval=" << options.history_interval << "\n";
        std::cout << "output=" << std::filesystem::absolute(options.output_dir).string() << "\n";
        if (result.status != SolverStatus::Ok) {
            std::cerr << "error: " << result.message << " (last accepted time=" << solver.state().time << ")\n";
            return 1;
        }
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "error: " << ex.what() << "\n";
        return 1;
    }
}
