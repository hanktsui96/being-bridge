#import <Foundation/Foundation.h>
#import <CoreAudio/CoreAudio.h>
#import <CoreAudio/CATapDescription.h>
#import <CoreAudio/AudioHardwareTapping.h>
#include "pcm_stream.h"
#include <errno.h>
#include <libproc.h>
#include <limits.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { MaxSeconds = 30, WindowsPerSecond = 20, MaxWindows = (MaxSeconds + 1) * WindowsPerSecond };

// 僅有 Core Audio 的 I/O 執行緒寫入；停機及移除 I/O 程序後才讀取。
typedef struct {
    uint64_t callbacks, samples, nonzero;
    double squares, peak;
    unsigned windowFrames, partialFrames, windows;
    double partialSquares;
    double envelope[MaxWindows];
    // 只在明確指定合成音源比對時，保留每個窗口的第一個有號樣本。
    bool referenceCheck;
    float firstSamples[MaxWindows];
    bool invalidData;
} Meter;

static OSStatus measure(AudioObjectID device, const AudioTimeStamp *now,
                        const AudioBufferList *input, const AudioTimeStamp *inputTime,
                        AudioBufferList *output, const AudioTimeStamp *outputTime, void *context) {
    Meter *m = context;
    m->callbacks++;
    if (!input || !input->mNumberBuffers) return noErr;
    if (input->mNumberBuffers != 1 || input->mBuffers[0].mNumberChannels != 1) {
        m->invalidData = true;
        return noErr;
    }
    const AudioBuffer *b = &input->mBuffers[0];
    if (!b->mData || !b->mDataByteSize) return noErr;
    if (b->mDataByteSize % sizeof(float)) {
        m->invalidData = true;
        return noErr;
    }
    const float *pcm = b->mData;
    size_t count = b->mDataByteSize / sizeof(*pcm);
    for (size_t i = 0; i < count; ++i) {
        double sample = pcm[i];
        if (!isfinite(sample)) {
            m->invalidData = true;
            return noErr;
        }
        double square = sample * sample;
        m->samples++;
        m->nonzero += sample != 0;
        m->squares += square;
        m->peak = fmax(m->peak, fabs(sample));
        m->partialSquares += square;
        if (m->referenceCheck && m->partialFrames == 0 && m->windows < MaxWindows) {
            m->firstSamples[m->windows] = pcm[i];
        }
        if (++m->partialFrames == m->windowFrames) {
            if (m->windows < MaxWindows) {
                m->envelope[m->windows++] = sqrt(m->partialSquares / m->windowFrames);
            }
            m->partialSquares = 0;
            m->partialFrames = 0;
        }
    }
    return noErr;
}

static volatile sig_atomic_t interrupted;
static volatile sig_atomic_t statusFD = STDOUT_FILENO;

static void requestStop(int sig) {
    interrupted = sig;
}

// 同步系統呼叫也可能停在授權對話窗；私有 tap 與私有裝置隨此程序結束。
static void timeoutExit(int sig) {
    static const char message[] = "status=system_call_timeout\n";
    (void)write(statusFD, message, sizeof(message) - 1);
    _exit(124);
}

static long positiveNumber(const char *s, long maximum) {
    char *end;
    errno = 0;
    long value = strtol(s, &end, 10);
    return !errno && end != s && *end == '\0' && value > 0 && value <= maximum ? value : 0;
}

static OSStatus getProperty(AudioObjectID object, AudioObjectPropertySelector selector,
                            UInt32 qualifierSize, const void *qualifier, UInt32 size, void *data) {
    AudioObjectPropertyAddress address = {selector, kAudioObjectPropertyScopeGlobal,
                                          kAudioObjectPropertyElementMain};
    return AudioObjectGetPropertyData(object, &address, qualifierSize, qualifier, &size, data);
}

static bool processGone(pid_t pid) {
    return kill(pid, 0) == -1 && errno == ESRCH;
}

static int reportError(FILE *log, const char *stage, OSStatus err) {
    fprintf(log, "stage=%s osstatus=%d\n", stage, (int)err);
    // HAL 的一般錯誤或靜音都不能單獨證明使用者拒絕。
    if (err == kAudioDevicePermissionsError || err == 'perm') fputs("status=permission_error\n", log);
    else if (err == kAudioDeviceUnsupportedFormatError) fputs("status=format_error\n", log);
    else fputs("status=coreaudio_error\n", log);
    return 2;
}

static int listSources(void) {
    AudioObjectPropertyAddress listAddress = {kAudioHardwarePropertyProcessObjectList,
        kAudioObjectPropertyScopeGlobal, kAudioObjectPropertyElementMain};
    UInt32 size = 0;
    OSStatus err = AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &listAddress, 0, NULL, &size);
    if (err) return reportError(stderr, "list_size", err);
    NSMutableData *storage = [NSMutableData dataWithLength:size];
    if (size) err = AudioObjectGetPropertyData(kAudioObjectSystemObject, &listAddress, 0, NULL,
                                               &size, storage.mutableBytes);
    if (err) return reportError(stderr, "list_sources", err);
    const AudioObjectID *objects = storage.bytes;
    NSMutableArray *sources = [NSMutableArray array];
    for (unsigned i = 0; i < size / sizeof(*objects); ++i) {
        UInt32 active = 0;
        pid_t pid = 0;
        if (getProperty(objects[i], kAudioProcessPropertyIsRunningOutput, 0, NULL, sizeof(active), &active)
            || !active || getProperty(objects[i], kAudioProcessPropertyPID, 0, NULL, sizeof(pid), &pid)
            || pid <= 0 || pid == getpid()) continue;
        char name[PROC_PIDPATHINFO_MAXSIZE] = {0};
        proc_name(pid, name, sizeof(name));
        NSString *label = [NSString stringWithUTF8String:name];
        [sources addObject:@{@"pid": @(pid), @"name": label.length ? label : @"(unknown)"}];
    }
    NSData *json = [NSJSONSerialization dataWithJSONObject:sources options:0 error:nil];
    if (!json || fwrite(json.bytes, 1, json.length, stdout) != json.length) return 2;
    putchar('\n');
    return 0;
}

static void printLevels(const Meter *m) {
    printf("callbacks=%llu samples=%llu nonzero=%llu rms=%.9g peak=%.9g\n",
           (unsigned long long)m->callbacks, (unsigned long long)m->samples,
           (unsigned long long)m->nonzero, m->samples ? sqrt(m->squares / m->samples) : 0, m->peak);
    printf("envelope_50ms_rms=");
    for (unsigned i = 0; i < m->windows; ++i) {
        printf("%s%.7g", i ? "," : "", m->envelope[i]);
    }
    putchar('\n');
    if (m->referenceCheck) {
        printf("checkpoint_50ms_first_sample=");
        for (unsigned i = 0; i < m->windows; ++i) {
            printf("%s%.9g", i ? "," : "", m->firstSamples[i]);
        }
        putchar('\n');
    }
}

static bool cleanupOK(const char *stage, OSStatus err) {
    if (err == noErr) return true;
    fprintf(stderr, "cleanup_stage=%s osstatus=%d\n", stage, (int)err);
    return false;
}

// pid == 0 擷取全機播放，seconds == 0 選用串流。
static int capture(pid_t pid, unsigned seconds, bool mute, bool referenceCheck) {
    AudioObjectID process = kAudioObjectUnknown, tap = kAudioObjectUnknown, device = kAudioObjectUnknown;
    AudioDeviceIOProcID ioProc = NULL;
    bool started = false, clean = true;
    const char *result = NULL;
    const char *stage = "resolve_pid";
    Meter m = {.referenceCheck = referenceCheck};
    bool systemAudio = pid == 0;
    bool streaming = seconds == 0;
    PCMStream pcm = {0};
    FILE *log = streaming ? stderr : stdout;
    AudioStreamBasicDescription format = {0};
    CATapDescription *desc = nil;
    NSDictionary *config = nil;
    OSStatus err = noErr;
    uint64_t deadline;

    if (systemAudio) fputs("source=system_audio\n", log);
    else fprintf(log, "source_pid=%d seconds=%u mode=%s\n", pid, seconds, mute ? "mute-while-tapped" : "unmuted");
    if (!systemAudio && processGone(pid)) {
        fputs("status=source_gone\n", log);
        return 3;
    }
    alarm(60);
    if (systemAudio) {
        // 排除清單為空，讓 Core Audio 自動納入新開始播放的程序。
        desc = [[CATapDescription alloc] initMonoGlobalTapButExcludeProcesses:@[]];
    } else {
        err = getProperty(kAudioObjectSystemObject, kAudioHardwarePropertyTranslatePIDToProcessObject,
                          sizeof(pid), &pid, sizeof(process), &process);
        if (err) goto cleanup;
        if (process == kAudioObjectUnknown) {
            result = "source_unavailable";
            goto cleanup;
        }
        desc = [[CATapDescription alloc] initMonoMixdownOfProcesses:@[@(process)]];
    }
    desc.privateTap = YES;
    desc.name = @"Being Bridge M0";
    desc.muteBehavior = mute ? CATapMutedWhenTapped : CATapUnmuted;
    if (@available(macOS 26.0, *)) desc.processRestoreEnabled = NO;
    stage = "create_tap";
    fputs("phase=create_tap\n", log);
    err = AudioHardwareCreateProcessTap(desc, &tap);
    if (err) goto cleanup;

    stage = "tap_format";
    err = getProperty(tap, kAudioTapPropertyFormat, 0, NULL, sizeof(format), &format);
    if (err) goto cleanup;
    fprintf(log, "sample_rate=%.9g channels=%u bits=%u bytes_per_frame=%u format_id=0x%08x flags=0x%x\n",
           format.mSampleRate, format.mChannelsPerFrame, format.mBitsPerChannel,
           format.mBytesPerFrame, format.mFormatID, format.mFormatFlags);
    if (format.mFormatID != kAudioFormatLinearPCM || !(format.mFormatFlags & kAudioFormatFlagIsFloat)
        || (format.mFormatFlags & kAudioFormatFlagIsBigEndian) || format.mBitsPerChannel != 32
        || format.mChannelsPerFrame != 1 || format.mBytesPerFrame != sizeof(float)
        || !isfinite(format.mSampleRate) || format.mSampleRate < 1000 || format.mSampleRate > 768000) {
        result = "format_error";
        goto cleanup;
    }
    m.windowFrames = (unsigned)llround(format.mSampleRate / WindowsPerSecond);
    if (streaming && !preparePCMStream(&pcm, format.mSampleRate)) {
        result = "stream_setup_error";
        goto cleanup;
    }
    config = @{
        @kAudioAggregateDeviceNameKey: @"Being Bridge M0 (private)",
        @kAudioAggregateDeviceUIDKey: NSUUID.UUID.UUIDString,
        @kAudioAggregateDeviceIsPrivateKey: @YES,
        @kAudioAggregateDeviceTapListKey: @[@{@kAudioSubTapUIDKey: desc.UUID.UUIDString}],
        @kAudioAggregateDeviceTapAutoStartKey: @NO,
    };
    stage = "create_aggregate";
    err = AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)config, &device);
    if (err) goto cleanup;
    stage = "create_io";
    err = AudioDeviceCreateIOProcID(device, streaming ? enqueuePCM : measure,
                                    streaming ? (void *)&pcm : (void *)&m, &ioProc);
    if (err) goto cleanup;
    stage = "start_io";
    fputs("phase=start_io permission_may_be_requested=1\n", log);
    err = AudioDeviceStart(device, ioProc);
    if (err) goto cleanup;
    started = true;
    alarm(0);
    if (streaming) {
        fputs("phase=streaming\n", log);
        while (!interrupted && (systemAudio || !processGone(pid))) {
            bool busy;
            result = drainPCM(&pcm, &busy);
            if (result) break;
            if (!busy) usleep(5000);
        }
        if (!result) result = interrupted ? "stopped" : "source_gone";
        goto cleanup;
    }
    puts("phase=measuring");
    deadline = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + (uint64_t)seconds * 1000000000;
    while (!interrupted && clock_gettime_nsec_np(CLOCK_UPTIME_RAW) < deadline && (systemAudio || !processGone(pid))) {
        usleep(20000);
    }

cleanup:
    alarm(10);
    if (started) clean &= cleanupOK("stop_io", AudioDeviceStop(device, ioProc));
    if (ioProc) clean &= cleanupOK("destroy_io", AudioDeviceDestroyIOProcID(device, ioProc));
    if (device) clean &= cleanupOK("destroy_aggregate", AudioHardwareDestroyAggregateDevice(device));
    if (tap) clean &= cleanupOK("destroy_tap", AudioHardwareDestroyProcessTap(tap));
    if (started && streaming) {
        uint64_t written = atomic_load(&pcm.written), consumed = atomic_load(&pcm.consumed);
        fprintf(log, "delivered_bytes=%llu pending_bytes=%llu\n",
                (unsigned long long)consumed, (unsigned long long)(written - consumed));
    }
    free(pcm.buffer);
    alarm(0);
    if (!clean) {
        fputs("status=cleanup_error\n", log);
        return 2;
    }
    if (err) return reportError(log, stage, err);
    if (started && !streaming) {
        printLevels(&m);
        if (interrupted) result = "interrupted";
        else if (!systemAudio && processGone(pid)) result = "source_gone";
        else if (m.invalidData) result = "format_error";
        else if (!m.callbacks) result = "no_callbacks";
        else if (!m.samples) result = "no_samples";
        else result = m.nonzero ? "signal" : "silence";
    }
    fprintf(log, "status=%s\n", result);
    if (streaming) return !strcmp(result, "stopped") || !strcmp(result, "consumer_closed") ? 0 : 3;
    return started && (!strcmp(result, "signal") || !strcmp(result, "silence")) ? 0 : 3;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "--list-sources")) return listSources();
        bool streaming = argc >= 3 && !strcmp(argv[1], "--stream");
        bool mute = false, referenceCheck = false;
        const char *source = argc >= 3 ? argv[streaming ? 2 : 1] : "";
        bool systemAudio = !strcmp(source, "--system-audio");
        long pid = positiveNumber(source, INT_MAX);
        long seconds = !streaming && argc >= 3 ? positiveNumber(argv[2], MaxSeconds) : 0;
        bool valid = (systemAudio || pid > 0) && (streaming || seconds > 0);
        for (int i = 3; i < argc && valid; ++i) {
            if (!strcmp(argv[i], "--mute-while-tapped") && !mute) mute = true;
            else if (!streaming && !strcmp(argv[i], "--reference-checkpoint") && !referenceCheck) referenceCheck = true;
            else valid = false;
        }
        if (!valid) {
            fprintf(stderr, "Usage: BeingBridgeM0Probe PID|--system-audio SECONDS(1..%d) [--mute-while-tapped] [--reference-checkpoint]\n", MaxSeconds);
            fputs("       BeingBridgeM0Probe --stream PID|--system-audio [--mute-while-tapped] | PCM_CONSUMER\n"
                  "       BeingBridgeM0Probe --list-sources\n", stderr);
            return 64;
        }
        if (streaming && isatty(STDOUT_FILENO)) {
            fputs("status=stdout_requires_pipe\n", stderr);
            return 64;
        }
        if (streaming) statusFD = STDERR_FILENO;
        setvbuf(stdout, NULL, _IOLBF, 0);
        signal(SIGINT, requestStop);
        signal(SIGTERM, requestStop);
        signal(SIGALRM, timeoutExit);
        signal(SIGPIPE, SIG_IGN);
        return capture((pid_t)pid, (unsigned)seconds, mute, referenceCheck);
    }
}
