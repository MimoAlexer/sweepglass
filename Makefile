CXX ?= c++
PYTHON ?= python3
CXXFLAGS ?= -O3 -g0
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow
COMPILE = $(CXX) $(CPPFLAGS) -Isrc $(CXXFLAGS) -std=c++17 $(WARNINGS)
SOURCES := $(wildcard src/*.cpp)
OBJECTS := $(patsubst src/%.cpp,build/%.o,$(SOURCES))
TEST_BINS := $(addprefix build/test_,spectrum refine features tracker pitch stereo overlay geometry events psd meter envelope marks pcm32 band_frame coherence phase delay align bands peak_filter band_layout flux onsets onset_strip harmonics level_scale note_detector midi_clock output cue_table cue_encode detected_cues cue_strip noise_profile noise_robust residual summary_dsp reassign reassigned_grid float_sample float64 matrix zip_stream comparison frame_comparison comparison_audio comparison_meter error_ranges error_strip k_weighting loudness program_power loudness_range loudness_trace true_peak gain_plan program_layout mel mfcc mel_grid mfcc_delta feature_rows chroma triad triad_sequence even_refine even_signal duration_grid batch_paths json_text batch_execution batch_report_execution)

.PHONY: all test demo bench sweep peak-sweep compare-windows noise-sweep delay-sweep interop float-interop matrix-interop feature-interop matrix-bench midi-interop cue-interop loudness-interop clean
all: sweepglass

sweepglass: $(OBJECTS)
	$(CXX) $(LDFLAGS) $^ -lz $(LDLIBS) -o $@

build/%.o: src/%.cpp | build
	$(COMPILE) -MMD -MP -c $< -o $@

$(filter-out build/test_geometry build/test_residual build/test_summary_dsp build/test_reassigned_grid build/test_float_sample build/test_comparison_audio build/test_error_ranges build/test_program_layout build/test_mel_grid build/test_even_refine build/test_even_signal build/test_batch_execution build/test_batch_report_execution,$(TEST_BINS)): build/test_%: build/%.o
$(TEST_BINS): build/test_%: tests/test_%.cpp | build
	$(COMPILE) -MMD -MP -MF $@.d -MT $@ $(LDFLAGS) $(filter %.cpp %.o,$^) $(LDLIBS) -o $@

build/test_refine build/test_features build/test_noise_profile build/test_reassign: build/spectrum.o
build/test_band_frame build/test_noise_robust: build/noise_profile.o
build/test_output: build/interrupt.o
build/test_residual: build/pcm32.o
build/test_pcm32 build/test_residual build/test_float64 build/test_program_layout: build/wave_layout.o
build/test_summary_dsp: build/features.o build/psd.o
build/test_reassigned_grid: build/axis.o
build/test_mel_grid: build/axis.o build/mel.o
build/test_feature_rows: build/mfcc_delta.o
build/test_even_refine: build/refine.o
build/test_batch_execution build/test_batch_report_execution: build/batch.o build/batch_paths.o build/json_text.o build/output.o build/options.o build/duration_grid.o build/help.o build/interrupt.o
build/test_even_signal: build/spectrum.o build/psd.o build/coherence.o build/bands.o build/features.o build/flux.o build/delay.o build/pitch.o
build/test_cue_encode build/test_cue_strip: build/cue_table.o
build/test_stereo: LDLIBS += -pthread
build/test_zip_stream: LDLIBS += -lz
build/test_comparison_meter: build/frame_comparison.o
build/test_loudness build/test_program_power: build/k_weighting.o
build/test_comparison_audio: build/output.o build/interrupt.o build/float64.o build/pcm32.o \
                             build/wave_layout.o build/cue_encode.o build/cue_table.o
build/test_comparison: build/coherence.o build/psd.o build/spectrum.o

build:
	mkdir -p $@

test: sweepglass $(TEST_BINS)
	@set -e; for suite in $(TEST_BINS); do ./$$suite; done
	$(PYTHON) -B -m unittest discover -s tests -p 'test_*.py'

demo: sweepglass
	$(PYTHON) examples/demo.py ./sweepglass

bench: sweepglass
	$(PYTHON) tools/benchmark.py ./sweepglass

matrix-bench: sweepglass
	$(PYTHON) tools/benchmark.py ./sweepglass --matrix-only

feature-interop: sweepglass
	OPENBLAS_NUM_THREADS=1 $(PYTHON) -B tools/feature_interop.py ./sweepglass

matrix-interop: sweepglass
	OPENBLAS_NUM_THREADS=1 $(PYTHON) -B tools/matrix_interop.py ./sweepglass

peak-sweep: sweepglass
	$(PYTHON) -B tools/peak_sweep.py ./sweepglass

noise-sweep: sweepglass
	$(PYTHON) tools/noise_sweep.py ./sweepglass

delay-sweep: sweepglass
	$(PYTHON) tools/delay_sweep.py ./sweepglass

loudness-interop: sweepglass
	$(PYTHON) -B tools/loudness_interop.py ./sweepglass

cue-interop: sweepglass
	$(PYTHON) tools/cue_interop.py ./sweepglass

midi-interop: sweepglass
	java -Djava.awt.headless=true tools/CheckMidi.java ./sweepglass

interop: sweepglass
	$(PYTHON) tools/rf64_interop.py ./sweepglass

float-interop: sweepglass
	$(PYTHON) tools/rf64_interop.py ./sweepglass --float

sweep: sweepglass
	$(PYTHON) tools/tracking_sweep.py ./sweepglass

compare-windows: sweepglass
	$(PYTHON) tools/tracking_sweep.py ./sweepglass --pad-to 2048

clean:
	$(RM) sweepglass $(OBJECTS) $(OBJECTS:.o=.d) $(TEST_BINS) $(TEST_BINS:=.d)

-include $(OBJECTS:.o=.d) $(TEST_BINS:=.d)

.PHONY: release
release:
	SWEEPGLASS_MAKE="$(MAKE)" $(PYTHON) tools/release.py
