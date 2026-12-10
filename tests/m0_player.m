// M0 測試來源。輸入短語音檔，循環播放到預設輸出；標準輸入每行一個指令。
// play 恢復有聲播放、mute 在混音器歸零、pause 暫停、restart 從頭播放、quit 結束。
#import <AVFoundation/AVFoundation.h>
#include <Availability.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static const float playbackGain = 0.20f;

static void scheduleLoop(AVAudioPlayerNode *node, AVAudioPCMBuffer *buffer) {
    [node scheduleBuffer:buffer atTime:nil options:AVAudioPlayerNodeBufferLoops completionHandler:nil];
}

static BOOL connectPlayer(AVAudioEngine *engine, AVAudioPlayerNode *player, AVAudioMixerNode *mixer,
                          AVAudioFormat *format, NSError **error) {
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 270000
    if (@available(macOS 27.0, *)) return [engine connect:player to:mixer format:format error:error];
#endif
    [engine connect:player to:mixer format:format];
    return YES;
}

static BOOL startPlayback(AVAudioPlayerNode *player, NSError **error) {
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 270000
    if (@available(macOS 27.0, *)) return [player playAndReturnError:error];
#endif
    [player play];
    return player.isPlaying;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 2) {
            fprintf(stderr, "usage: m0_player SHORT_AUDIO_FILE\n");
            return 2;
        }
        NSError *error = nil;
        NSURL *source = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
        AVAudioFile *file = [[AVAudioFile alloc] initForReading:source error:&error];
        if (!file || file.length <= 0 || file.length > UINT32_MAX) {
            fprintf(stderr, "invalid audio file: %s\n", error.localizedDescription.UTF8String ?: "invalid frame count");
            return 1;
        }
        AVAudioPCMBuffer *clip = [[AVAudioPCMBuffer alloc] initWithPCMFormat:file.processingFormat
                                                              frameCapacity:(AVAudioFrameCount)file.length];
        if (!clip || ![file readIntoBuffer:clip error:&error] || clip.frameLength == 0) {
            fprintf(stderr, "cannot decode clip: %s\n", error.localizedDescription.UTF8String ?: "empty buffer");
            return 1;
        }

        AVAudioEngine *engine = [AVAudioEngine new];
        AVAudioPlayerNode *player = [AVAudioPlayerNode new];
        [engine attachNode:player];
        AVAudioMixerNode *mixer = engine.mainMixerNode;
        if (!connectPlayer(engine, player, mixer, clip.format, &error)) {
            fprintf(stderr, "mixer connection failed: %s\n", error.localizedDescription.UTF8String);
            return 1;
        }
        mixer.outputVolume = playbackGain;
        if (![engine startAndReturnError:&error]) {
            fprintf(stderr, "output failed: %s\n", error.localizedDescription.UTF8String);
            return 1;
        }
        scheduleLoop(player, clip);
        if (!startPlayback(player, &error)) {
            fprintf(stderr, "playback failed: %s\n", error.localizedDescription.UTF8String ?: "player did not start");
            return 1;
        }
        setvbuf(stdout, NULL, _IOLBF, 0);
        printf("READY pid=%d frames=%u sample_rate=%.0f gain=%.2f\n",
               getpid(), clip.frameLength, clip.format.sampleRate, mixer.outputVolume);

        char line[64];
        while (fgets(line, sizeof(line), stdin)) {
            line[strcspn(line, "\r\n")] = '\0';
            if (strcmp(line, "quit") == 0) break;
            if (strcmp(line, "mute") == 0) {
                mixer.outputVolume = 0;
            } else if (strcmp(line, "pause") == 0) {
                [player pause];
            } else if (strcmp(line, "play") == 0 || strcmp(line, "restart") == 0) {
                if (strcmp(line, "restart") == 0) {
                    [player stop];
                    scheduleLoop(player, clip);
                }
                mixer.outputVolume = playbackGain;
            } else {
                puts("ERROR expected play|mute|pause|restart|quit");
                continue;
            }
            if (strcmp(line, "pause") != 0 && !player.isPlaying && !startPlayback(player, &error)) {
                fprintf(stderr, "playback failed: %s\n", error.localizedDescription.UTF8String ?: "player did not start");
                return 1;
            }
            printf("STATE %s playing=%d gain=%.2f\n", line, player.isPlaying, mixer.outputVolume);
        }
        [player stop];
        [engine stop];
        puts("STOPPED");
    }
    return 0;
}
