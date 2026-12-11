#import "DeckDisplay.h"
#include <fcntl.h>

@implementation DeckDisplay {
    NSTask *task;
    NSFileHandle *writer;
    NSDictionary *lastFrame;
    NSData *pending;
    BOOL writing;
}

- (BOOL)openConnector:(NSString *)path disconnected:(void (^)(void))notify {
    [self close];
    NSTask *next = [NSTask new];
    next.executableURL = [NSURL fileURLWithPath:path];
    next.arguments = @[@"--overlay"];
    NSPipe *pipe = [NSPipe pipe];
    next.standardInput = pipe;
    next.standardOutput = NSFileHandle.fileHandleWithNullDevice;
    fcntl(pipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1);
    __weak DeckDisplay *weakSelf = self;
    next.terminationHandler = ^(NSTask *ended) {
        dispatch_async(dispatch_get_main_queue(), ^{
            DeckDisplay *display = weakSelf;
            if (display && ended == display->task) {
                [display close];
                notify();
            }
        });
    };
    if (![next launchAndReturnError:nil]) return NO;
    task = next;
    writer = pipe.fileHandleForWriting;
    return YES;
}

- (void)flush {
    if (writing || !pending || !task) return;
    NSData *record = pending;
    pending = nil;
    writing = YES;
    NSFileHandle *file = writer;
    NSTask *current = task;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        BOOL ok = [file writeData:record error:nil];
        dispatch_async(dispatch_get_main_queue(), ^{
            if (current != self->task) return;
            self->writing = NO;
            if (!ok && current.running) [current terminate];
            else [self flush];
        });
    });
}

- (void)present:(NSDictionary *)frame {
    if (!task || [frame isEqual:lastFrame]) return;
    NSMutableData *record = [[NSJSONSerialization dataWithJSONObject:frame options:0 error:nil] mutableCopy];
    if (!record) return;
    [record appendBytes:"\n" length:1];
    lastFrame = frame;
    pending = record;
    [self flush];
}

- (void)close {
    NSTask *old = task;
    task = nil;
    pending = nil;
    lastFrame = nil;
    writing = NO;
    if (old.running) [old terminate];
    [writer closeAndReturnError:nil];
    writer = nil;
}
@end
