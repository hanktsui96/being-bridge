// C 介面只跨越程序內的 Python/C++ 邊界。輸入 PCM 與單次辨識結果均留在記憶體。
#include <ggml-backend.h>
#include <whisper.h>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <new>
#include <string>
#include <vector>

struct Session {
    whisper_context *model;
    std::string text;
};

static void quiet(enum ggml_log_level, const char *, void *) {}

static std::vector<float> pcm_samples(const uint8_t *pcm, int frames) {
    std::vector<float> audio(frames);
    for (int i = 0; i < frames; ++i) {
        int16_t value;
        std::memcpy(&value, pcm + 2 * static_cast<size_t>(i), sizeof(value));
        audio[i] = static_cast<float>(value) / 32768.0f;
    }
    return audio;
}

extern "C" Session *bb_whisper_open(const char *model_path) {
    whisper_log_set(quiet, nullptr);
    ggml_log_set(quiet, nullptr);
    ggml_backend_load_all();
    auto *model = whisper_init_from_file_with_params(model_path, whisper_context_default_params());
    if (!model) return nullptr;
    auto *session = new (std::nothrow) Session{model, {}};
    if (!session) whisper_free(model);
    return session;
}

extern "C" void bb_whisper_close(Session *session) {
    if (session) {
        whisper_free(session->model);
        delete session;
    }
}

extern "C" const char *bb_whisper_detect(Session *session, const uint8_t *pcm, int frames, float *score) {
    if (!session || !pcm || frames < 1 || !score) return nullptr;
    try {
        auto audio = pcm_samples(pcm, frames);
        if (whisper_pcm_to_mel(session->model, audio.data(), frames, 4) != 0) return nullptr;
        std::vector<float> probabilities(whisper_lang_max_id() + 1);
        int id = whisper_lang_auto_detect(session->model, 0, 4, probabilities.data());
        if (id < 0 || static_cast<size_t>(id) >= probabilities.size()) return nullptr;
        *score = probabilities[id];
        if (!std::isfinite(*score)) return nullptr;
        return whisper_lang_str(id);
    } catch (const std::exception &) {
        return nullptr;
    }
}

extern "C" const char *bb_whisper_decode(Session *session, const uint8_t *pcm, int frames,
                                        const char *language, const char **detected) {
    if (!session || !pcm || frames < 1 || !language || !detected) return nullptr;
    try {
        auto audio = pcm_samples(pcm, frames);
        auto options = whisper_full_default_params(WHISPER_SAMPLING_BEAM_SEARCH);
        options.language = language;
        options.n_threads = 4;
        options.no_context = true;
        options.no_timestamps = true;
        options.print_progress = options.print_special = options.print_realtime = options.print_timestamps = false;
        if (whisper_full(session->model, options, audio.data(), frames) != 0) return nullptr;
        session->text.clear();
        for (int i = 0; i < whisper_full_n_segments(session->model); ++i) {
            session->text.append(whisper_full_get_segment_text(session->model, i));
        }
        *detected = whisper_lang_str(whisper_full_lang_id(session->model));
        return session->text.c_str();
    } catch (const std::exception &) {
        return nullptr;
    }
}
