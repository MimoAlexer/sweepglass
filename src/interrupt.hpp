#pragma once

namespace sweepglass {

struct Interrupted {
    int signal;
};

// The handler only records a signal. Normal control flow unwinds the outputs.
void install_signal_handlers();
void check_interrupted();

}  // namespace sweepglass
