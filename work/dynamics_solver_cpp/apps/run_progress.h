#pragma once

#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <string_view>

// Optional side channel in the workbench's per-run working directory.
// Report only committed outer steps, independently of history output.
class RunProgress {
    using Clock = std::chrono::steady_clock;
    std::ofstream stream_;
    Clock::time_point next_{};
    double target_;
    double time_ = 0.;
    int step_ = 0;
    int written_ = -1;

    void publish() {
        stream_ << step_ << ' ' << time_ << ' ' << target_ << '\n' << std::flush;
        written_ = step_;
    }

public:
    explicit RunProgress(double target) : target_(target) {
#ifdef _MSC_VER
        char flag[2]{};
        size_t size = 0;
        if (getenv_s(&size, flag, sizeof(flag), "CABLE_WORKBENCH_PROGRESS") || flag[0] != '1') return;
#else
        const char* flag = std::getenv("CABLE_WORKBENCH_PROGRESS");
        if (!flag || std::string_view(flag) != "1") return;
#endif
        stream_.open("run.progress");
        stream_ << std::setprecision(17);
        accepted(0, 0.);
    }

    void accepted(int step, double time) {
        if (!stream_.is_open()) return;
        step_ = step;
        time_ = time;
        const auto now = Clock::now();
        if (now < next_ && time < target_) return;
        publish();
        next_ = now + std::chrono::milliseconds(200);
    }

    ~RunProgress() {
        if (stream_.is_open() && written_ != step_) publish();
    }
};
