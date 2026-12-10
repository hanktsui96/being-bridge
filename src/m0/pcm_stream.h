#pragma once

#include <CoreAudio/CoreAudio.h>
#include <stdatomic.h>
#include <stdbool.h>

// 單一 I/O 回呼寫入、主執行緒讀出。讀寫游標的單位為 byte，支援部分寫入管線。
typedef struct {
    unsigned char *buffer;
    size_t capacity;
    _Atomic uint64_t written;
    _Atomic uint64_t consumed;
    _Atomic int fault;
    double nextSampleTime;
    bool haveSampleTime;
} PCMStream;

bool preparePCMStream(PCMStream *stream, double rate);
OSStatus enqueuePCM(AudioObjectID device, const AudioTimeStamp *now,
                    const AudioBufferList *input, const AudioTimeStamp *inputTime,
                    AudioBufferList *output, const AudioTimeStamp *outputTime, void *context);
// 回傳終止原因，NULL 表示可繼續。busy 為 true 時可立即再讀取。
const char *drainPCM(PCMStream *stream, bool *busy);
