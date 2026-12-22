#include "interrupt.hpp"

#include <csignal>
#include <stdexcept>

namespace sweepglass {
namespace {

volatile std::sig_atomic_t pending = 0;

extern "C" void request_stop(int signal) {
    pending = signal;
}

void install(int signal, void (*handler)(int)) {
    struct sigaction action{};
    action.sa_handler = handler;
    sigemptyset(&action.sa_mask);
    action.sa_flags = SA_RESTART;
    if (sigaction(signal, &action, nullptr) != 0) {
        throw std::runtime_error("cannot set up signal handling");
    }
}

}  // namespace

void install_signal_handlers() {
    install(SIGINT, request_stop);
    install(SIGTERM, request_stop);
#ifdef SIGXFSZ
    // Let fwrite/fclose report a file-size limit so other exports remain intact.
    install(SIGXFSZ, SIG_IGN);
#endif
}

void check_interrupted() {
    const int signal = pending;
    if (signal) throw Interrupted{signal};
}

}  // namespace sweepglass
