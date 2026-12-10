#include "pcm_stream.h"
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { Healthy, FormatError, Overflow, Discontinuity };
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2 && ATOMIC_INT_LOCK_FREE == 2, "lock-free counters required");

bool preparePCMStream(PCMStream *s, double rate) {
    int flags = fcntl(STDOUT_FILENO, F_GETFL);
    if (flags == -1 || fcntl(STDOUT_FILENO, F_SETFL, flags | O_NONBLOCK) == -1) return false;
    s->capacity = (size_t)ceil(rate) * 2 * sizeof(float);
    s->buffer = calloc(1, s->capacity);
    return s->buffer != NULL;
}

OSStatus enqueuePCM(AudioObjectID device, const AudioTimeStamp *now,
                    const AudioBufferList *input, const AudioTimeStamp *inputTime,
                    AudioBufferList *output, const AudioTimeStamp *outputTime, void *context) {
    PCMStream *s = context;
    if (atomic_load_explicit(&s->fault, memory_order_relaxed) != Healthy) return noErr;
    if (!input || !input->mNumberBuffers) return noErr;
    const AudioBuffer *b = &input->mBuffers[0];
    size_t bytes = b->mDataByteSize;
    if (input->mNumberBuffers != 1 || b->mNumberChannels != 1 || bytes % sizeof(float)) {
        atomic_store(&s->fault, FormatError);
        return noErr;
    }
    if (!bytes) return noErr;
    if (!b->mData) {
        atomic_store(&s->fault, FormatError);
        return noErr;
    }
    if (inputTime && (inputTime->mFlags & kAudioTimeStampSampleTimeValid)) {
        if (s->haveSampleTime && fabs(inputTime->mSampleTime - s->nextSampleTime) > 0.5) {
            atomic_store(&s->fault, Discontinuity);
            return noErr;
        }
        s->nextSampleTime = inputTime->mSampleTime + bytes / sizeof(float);
        s->haveSampleTime = true;
    } else {
        s->haveSampleTime = false;
    }
    uint64_t end = atomic_load_explicit(&s->written, memory_order_relaxed);
    uint64_t begin = atomic_load_explicit(&s->consumed, memory_order_acquire);
    if (bytes > s->capacity - (end - begin)) {
        atomic_store(&s->fault, Overflow);
        return noErr;
    }
    size_t offset = end % s->capacity;
    size_t first = s->capacity - offset;
    if (first > bytes) first = bytes;
    memcpy(s->buffer + offset, b->mData, first);
    if (first < bytes) memcpy(s->buffer, (const unsigned char *)b->mData + first, bytes - first);
    atomic_store_explicit(&s->written, end + bytes, memory_order_release);
    return noErr;
}

const char *drainPCM(PCMStream *s, bool *busy) {
    *busy = false;
    switch (atomic_load(&s->fault)) {
        case FormatError: return "format_error";
        case Overflow: return "ring_overflow";
        case Discontinuity: return "audio_discontinuity";
    }
    uint64_t begin = atomic_load_explicit(&s->consumed, memory_order_relaxed);
    uint64_t end = atomic_load_explicit(&s->written, memory_order_acquire);
    if (begin == end) return NULL;
    size_t offset = begin % s->capacity;
    size_t available = end - begin;
    if (available > s->capacity - offset) available = s->capacity - offset;
    ssize_t sent = write(STDOUT_FILENO, s->buffer + offset, available);
    if (sent > 0) {
        atomic_store_explicit(&s->consumed, begin + sent, memory_order_release);
        *busy = true;
        return NULL;
    }
    if (sent < 0 && (errno == EAGAIN || errno == EINTR)) return NULL;
    return sent < 0 && errno == EPIPE ? "consumer_closed" : "output_error";
}
